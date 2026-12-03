"""Deterministic case/parser/gate tests, never native solver qualification."""

import copy
import csv
import math
import re
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

from opencad.io import dump_json, load_json
from opencad.schemas import Joint, RefinementLevel
from opencad.sim import openfoam
from opencad.sim import openfoam_sliding as sliding


def foam(path, body, cls="dictionary", obj=None):
    openfoam._write(path, cls, obj or path.name, body)


def write_points(path, xyz):
    foam(path, f"{len(xyz)}\n(\n" + "\n".join(sliding.vec(p) for p in xyz) + "\n)", "vectorField")


def annulus_mesh(root, sectors=16):
    """Two disconnected annular hex blocks stacked on the axis (rotor below, stator above), their common plane a
    pre-connected cyclicAMI pair, SI, for deterministic tests."""
    xyz, cells, faces = [], [], {}
    origin = np.array([0.01, 0.02, 0.03])
    for region, (z0, z1) in enumerate(((0.0, 0.01), (0.01, 0.02))):
        offset = len(xyz)
        for z in (z0, z1):
            for r in (0.01, 0.03):
                for i in range(sectors):
                    xyz.append(
                        origin + [r * math.cos(i * sliding.TAU / sectors), r * math.sin(i * sliding.TAU / sectors), z]
                    )

        def point(z, r, i, offset=offset):
            return offset + z * 2 * sectors + r * sectors + i % sectors

        for i in range(sectors):
            v = [
                point(z, r, j)
                for z, r, j in (
                    (0, 0, i),
                    (0, 1, i),
                    (0, 1, i + 1),
                    (0, 0, i + 1),
                    (1, 0, i),
                    (1, 1, i),
                    (1, 1, i + 1),
                    (1, 0, i + 1),
                )
            ]
            cell = len(cells)
            cells.append(v)
            centre = np.mean([xyz[p] for p in v], axis=0)
            for local in ((0, 1, 2, 3), (4, 5, 6, 7), (0, 4, 5, 1), (3, 2, 6, 7), (0, 3, 7, 4), (1, 5, 6, 2)):
                face = [v[j] for j in local]
                pts = np.asarray([xyz[p] for p in face])
                if np.dot(np.cross(pts[1] - pts[0], pts[2] - pts[0]), pts.mean(axis=0) - centre) < 0:
                    face.reverse()
                key = tuple(sorted(face))
                if key in faces:
                    faces[key]["neighbour"] = cell
                    continue
                z = (pts - origin)[:, 2]
                if np.allclose(z, 0.01):
                    patch = "amiR" if region == 0 else "amiS"
                elif np.allclose(z, 0):
                    patch = "inlet"
                elif np.allclose(z, 0.02):
                    patch = "outlet"
                else:
                    patch = "rotorWall" if region == 0 else "statorWall"
                faces[key] = {"face": face, "owner": cell, "patch": patch}
    internal = [f for f in faces.values() if "neighbour" in f]
    ordered = list(internal)
    patches = []
    for name, other in (
        ("inlet", ""),
        ("outlet", ""),
        ("rotorWall", ""),
        ("statorWall", ""),
        ("amiR", "amiS"),
        ("amiS", "amiR"),
    ):
        group = [f for f in faces.values() if "neighbour" not in f and f["patch"] == name]
        kind = "wall" if name.endswith("Wall") else "cyclicAMI" if other else "patch"
        pairing = f" neighbourPatch {other}; transform noOrdering;" if other else ""
        patches.append(f"{name} {{ type {kind};{pairing} nFaces {len(group)}; startFace {len(ordered)}; }}")
        ordered.extend(group)
    root.mkdir(parents=True)
    write_points(root / "points", xyz)
    foam(
        root / "faces",
        f"{len(ordered)}\n(\n" + "\n".join(f"4({' '.join(map(str, f['face']))})" for f in ordered) + "\n)",
        "faceList",
    )
    for name, values in (("owner", [f["owner"] for f in ordered]), ("neighbour", [f["neighbour"] for f in internal])):
        foam(root / name, f"{len(values)}\n(\n" + "\n".join(map(str, values)) + "\n)", "labelList")
    foam(root / "boundary", "6\n(\n" + "\n".join(patches) + "\n)", "polyBoundaryMesh")
    foam(
        root / "cellZones",
        f"1\n( rotorCells {{ type cellZone; cellLabels List<label> {sectors}("
        + " ".join(map(str, range(sectors)))
        + "); } )",
        "regIOobject",
    )


def machine_record(path, **changes):
    """OpenGrid's machine record for annulus_mesh: one AMI pair at the blocks' common plane."""
    pair = {
        "station": 1,
        "z_m": 0.04,
        "patches": ["amiR", "amiS"],
        "coplanarity_m": 0.0,
        "radial_extents_m": [[0.01, 0.03], [0.01, 0.03]],
        "radial_extent_difference_m": [0.0, 0.0],
        "weight_sum_range": [[0.99, 1.0], [0.97, 1.0]],
        "area_relative_difference": 0.0,
        "covered": True,
        **changes,
    }
    dump_json(path, {"name": "annulus", "ami_pairs": [pair]})
    return [pair]


@pytest.fixture
def setup(tmp_path):
    mesh = tmp_path / "mesh"
    annulus_mesh(mesh)
    machine_record(tmp_path / "machine.json")
    frame = {"origin": [10, 20, 30], "axis": [0, 0, 1], "ref": [1, 0, 0]}
    child_frame = {**frame, "ref": [math.cos(math.pi / 6), math.sin(math.pi / 6), 0]}
    spin = Joint(
        name="spin",
        kind="revolute",
        parent="case",
        child="shaft",
        parent_frame=frame,
        child_frame=child_frame,
        angle=30,
        drive={"speed": 600},
    )
    attach = Joint(name="attach", kind="rigid", parent="shaft", child="rotor", parent_frame=frame, child_frame=frame)
    roles = {
        "inlet": "inlet",
        "outlet": "outlet",
        "rotorWall": "rotating_wall",
        "statorWall": "wall",
        "amiR": "interface",
        "amiS": "interface",
    }
    contract = NS(
        datum_part="case", joints=[spin, attach], boundaries=[NS(name=n, role=r, body="air") for n, r in roles.items()]
    )
    geom = NS(
        contract=contract,
        actx=NS(results_dir=tmp_path / "assembly", design_dir=tmp_path),
        work_dir=lambda sid: tmp_path / "sim" / sid,
    )
    dump_json(
        geom.actx.results_dir / "export/placements.json", {p: np.eye(4).tolist() for p in ("case", "shaft", "rotor")}
    )
    inputs = {
        key: NS(value=value, unit=unit)
        for key, value, unit in (
            ("fluidDensity", 1.2, "kg/m3"),
            ("fluidViscosity", 1.8e-5, "Pa s"),
            ("reservoirPressure", 101325, "Pa"),
            ("reservoirTemperature", 293.15, "K"),
        )
    }
    settings = {
        "fluid": "air",
        "rotor": "rotor",
        "rotation_joint": "spin",
        "rotating_cell_zone": "rotorCells",
        "sliding_mesh": str(mesh),
        "machine_record": str(tmp_path / "machine.json"),
        "full_annulus": True,
        "boundary_mode": "reservoir_backpressure",
        "machine_mode": "turbine",
        "time_step_policy": "courant",
        "delta_t": 0.001,
        "max_co": 0.5,
        "end_time": 0.3,
        "write_interval": 0.02,
        "startup_periods": 1,
        "average_periods": 2,
        "phase_bins": 8,
        "min_samples_per_bin": 2,
        "turbulence_model": "laminar",
    }
    sim = NS(
        id="transient",
        solver="openfoam_sliding",
        physics="cfd_transient",
        settings=settings,
        inputs=inputs,
        bodies=["air", "rotor"],
        regions=[],
        cases=["run"],
        levels=lambda: [RefinementLevel(factor=1)],
    )
    case = NS(values={"pressureDropPa": 200}, units={"pressureDropPa": "Pa"})
    return sim, geom, case, mesh


def prepare(setup, root):
    sim, geom, case, mesh = setup
    return sliding.write_case(root, sim, geom, case, mesh)


def checked(root):
    (root / "log.checkMesh.pre").write_text("Mesh OK.\nEnd\n")


def history(controls):
    t = np.linspace(
        controls.start_time + controls.delta_t,
        controls.end_time,
        round((controls.end_time - controls.start_time) / controls.delta_t),
    )
    out = {key: np.zeros_like(t) for key in sliding.HISTORY_COLUMNS}
    out.update(
        time=t,
        mass_in=np.full_like(t, -0.12),
        mass_out=np.full_like(t, 0.12),
        torque=np.full_like(t, 0.1),
        p_in=np.full_like(t, 200),
        p_out=np.zeros_like(t),
        energy_in=np.full_like(t, -10),
        energy_out=np.full_like(t, 1),
        kinetic_energy=np.ones_like(t),
        wall_power=np.full_like(t, controls.omega * 0.1),
        dissipation=np.full_like(t, 9 - controls.omega * 0.1),
    )
    return out


def synthetic_solve(root, info):
    """Writes fabricated native-shaped artifacts, explicitly only for parser/gate tests."""
    controls, rotation = sliding.Controls(**info["controls"]), sliding.Rotation(**info["rotation"])
    mesh = sliding.Mesh.read(root / "constant/polyMesh")
    moving = mesh.moving_points(info["cell_zone"])
    times = list(np.arange(controls.start_time + controls.write_interval, controls.end_time, controls.write_interval))
    times.append(controls.end_time)
    for t in times:
        directory = root / format(t, ".17g")
        write_points(
            directory / "polyMesh/points", sliding.rotate_points(mesh.points, rotation, controls.omega * t, moving)
        )
        for field in (root / "0").iterdir():
            shutil.copyfile(field, directory / field.name)
        foam(
            directory / "phi",
            "dimensions [0 3 -1 0 0 0 0]; internalField uniform 0; boundaryField {}",
            "surfaceScalarField",
        )
    raw = history(controls)
    path = root / "postProcessing/sliding/history.csv"
    path.parent.mkdir(parents=True)
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(sliding.HISTORY_COLUMNS)
        writer.writerows(zip(*(raw[key] for key in sliding.HISTORY_COLUMNS)))
    log = "Exec : pimpleFoam\nSelecting dynamicFvMesh dynamicMotionSolverFvMesh\n"
    for t in raw["time"]:
        log += f"Courant Number mean: 0.1 max: 0.2\nTime = {t:.17g}\n"
        log += "Mesh Courant Number mean: 0.1 max: 0.15\n"
        log += "AMI: Patch source sum(weights) min:1 max:1 average:1\nAMI: Patch target sum(weights) min:1 max:1 average:1\n"
    (root / "log.pimpleFoam").write_text(log + "End\n")
    (root / "log.checkMesh.post").write_text("Mesh OK.\nEnd\n")
    (root / "lib").mkdir(exist_ok=True)
    (root / "lib/libopencadSlidingHistory.so").write_text("synthetic library evidence; NOT a native build")
    (root / "log.wmake").write_text("synthetic build evidence; NOT a native compilation")


def test_pimple_dynamic_ami_and_wall_dictionaries(setup, tmp_path):
    root = tmp_path / "case"
    info = prepare(setup, root)
    control = (root / "system/controlDict").read_text()
    motion = (root / "constant/dynamicMeshDict").read_text()
    u = (root / "0/U").read_text()
    assert "application pimpleFoam;" in control and "deltaT 5.0000000000000002e-05" in control
    assert "maxDeltaT 0.00097999999999999997" in control and info["initial_delta_t"] == pytest.approx(5e-5)
    assert "maxCo 0.40000000000000002; maxMeshCo 0.40000000000000002" in control
    assert info["solver_max_co"] == pytest.approx(0.4)
    assert "type AMIWeights" in control and "writeFields false" in control
    assert "ddtSchemes { default Euler; }" in (root / "system/fvSchemes").read_text()
    assert "PIMPLE" in (root / "system/fvSolution").read_text()
    assert "solver solidBody" in motion and "cellZone rotorCells" in motion
    assert "origin (0.01 0.02 0.029999999999999999)" in motion and "axis (0 0 1)" in motion
    assert not (root / "system/createPatchDict").exists()
    boundary = (root / "constant/polyMesh/boundary").read_text()
    assert boundary == (setup[3] / "boundary").read_text() and "_source" not in boundary
    assert (root / "machine.json").read_bytes() == (tmp_path / "machine.json").read_bytes()
    assert info["ami_pairs"] == [["amiR", "amiS"]]
    assert "rotorWall { type movingWallVelocity" in u and "statorWall { type noSlip" in u
    assert u.count("type pressureInletOutletVelocity") == 2 and u.count("type cyclicAMI") == 2
    assert "internalField uniform (0 0 0)" in u
    assert not (root / "constant/MRFProperties").exists()
    assert "simpleFoam" not in control and "MRF" not in motion
    observer = (root / "slidingSupport/slidingHistory.C").read_text()
    assert "const vector axis (0, 0, 1);" in observer  # C++ constructors need commas, unlike dictionaries
    assert "@ORIGIN@" not in observer and "@COLUMNS@" not in observer
    assert "type coded" not in control and "type opencadSlidingHistory" in control
    assert "slidingSupport/slidingHistory.C" in info["input_files"]
    assert "slidingSupport/Make/options" in info["input_files"]
    assert info["initialization"]["absolute_pressure_pa"] > 0 and info["initialization"]["temperature_K"] > 0
    assert info["start_phase"]["absolute_angle_rad"] == pytest.approx(math.pi / 6)
    checked(root)
    sliding.preflight(root, setup[0], info)


def test_rotating_wall_on_fixed_mesh_uses_physical_wall_velocity(setup, tmp_path):
    sim, geom, case, _ = setup
    rotation, joint = sliding.resolve_rotation(sim, geom)
    controls = sliding.Controls.from_settings(sim.settings, sliding.angular_speed(sim, case, joint))
    physical = sliding.physical_inputs(sim, case)
    roles = {
        "inlet": "inlet",
        "outlet": "outlet",
        "rotorWall": "rotating_wall",
        "shaftCap": "rotating_fixed_mesh_wall",
        "statorWall": "wall",
        "amiR": "interface",
        "amiS": "interface",
    }
    root = tmp_path / "case"
    sliding.write_dictionaries(root, sim, rotation, physical, controls, roles)
    velocity = (root / "0/U").read_text()
    assert "rotorWall { type movingWallVelocity" in velocity
    assert (
        "shaftCap { type rotatingWallVelocity; origin (0.01 0.02 0.029999999999999999); "
        "axis (0 0 1); omega 62.831853071795862;"
    ) in velocity
    observer = (root / "slidingSupport/slidingHistory.C").read_text()
    assert 'name == "rotorWall" || name == "shaftCap"' in observer


def test_sst_case_declares_the_wall_distance_its_model_reads(setup, tmp_path):
    # OpenFOAM v2412's kOmegaSST constructs wallDist on its first solve and exits with FOAM FATAL IO ERROR
    # "Entry 'method' not found in dictionary system/fvSchemes/wallDist" when the dictionary is absent.
    sim, geom, case, mesh = setup
    sim.settings["turbulence_model"] = "kOmegaSST"
    root = tmp_path / "case"
    sliding.write_case(root, sim, geom, case, mesh)
    schemes = (root / "system/fvSchemes").read_text()
    assert re.search(r"wallDist\s*\{\s*method\s+meshWave;\s*\}", schemes)
    assert "simulationType RAS" in (root / "constant/turbulenceProperties").read_text()
    assert {"0/k", "0/omega", "0/nut", "system/fvSchemes"} <= set(load_json(root / "sliding-case.json")["input_files"])


def test_mesh_patch_boundaries_coexist_with_the_fluids_cad_boundaries(setup, tmp_path):
    sim, geom, case, mesh = setup
    native = [NS(name=b.name, role=b.role, body=b.body, select="mesh_patch") for b in geom.contract.boundaries]
    cad = [
        NS(name="IN", role="inlet", body="air", select="plane"),
        NS(name="rotorCad", role="rotating_wall", body="air", select="touching"),
    ]
    geom.contract.boundaries = cad + native
    geom.contract.operating_cases = [NS(id="run", values=case.values, units=case.units)]
    geom.contract.observables = []
    sliding.validate_assembly(sim, geom.contract)
    info = sliding.write_case(tmp_path / "case", sim, geom, case, mesh)
    assert info["patches"] == {b.name: b.role for b in native}
    geom.contract.boundaries = cad + [NS(**{**vars(b), "select": "rest"}) for b in native]
    with pytest.raises(ValueError, match="must match all declared fluid boundaries"):
        sliding.write_case(tmp_path / "cad-only", sim, geom, case, mesh)
    geom.contract.boundaries = cad + native[:-1]
    with pytest.raises(ValueError, match="must match all declared fluid boundaries"):
        sliding.write_case(tmp_path / "missing", sim, geom, case, mesh)


def test_native_nested_foam_header_is_removed(tmp_path):
    path = tmp_path / "cellZones"
    path.write_text(
        """
FoamFile
{
    version 2.0;
    format ascii;
    class regIOobject;
    object cellZones;
    meta { names 1 ( rotorCells ); }
}
1
(
rotorCells
{
    type cellZone;
    cellLabels List<label> 2(0 1);
}
)
"""
    )
    assert sliding.blocks(sliding.foam_text(path))["rotorCells"].strip().startswith("type cellZone")


@pytest.mark.parametrize(
    ("minimum", "maximum", "accepted"),
    [(0.945, 1.05, True), (0.949434, 1.0, True), (0.944999, 1.0, False), (0.945, 1.050001, False)],
)
def test_ami_bounds_apply_to_machine_record_and_native_steps(setup, tmp_path, minimum, maximum, accepted):
    path = tmp_path / "ami-limits.json"
    pair = machine_record(path, weight_sum_range=[[minimum, maximum], [1.0, 1.0]])
    controls = sliding.Controls.from_settings(setup[0].settings, 20 * math.pi)
    log = (
        f"Time = 0.3\nAMI: Patch source sum(weights) min:{minimum} max:{maximum} average:1\n"
        "AMI: Patch target sum(weights) min:1 max:1 average:1\n"
    )
    if accepted:
        assert sliding.machine_pairs(load_json(path)) == pair
        assert sliding.ami_evidence(log, [0.3], controls)["weight_bounds"] == [0.945, 1.05]
    else:
        with pytest.raises(ValueError, match="weight sums"):
            sliding.machine_pairs(load_json(path))
        with pytest.raises(ValueError, match="poorly weighted"):
            sliding.ami_evidence(log, [0.3], controls)


def test_ami_weight_order_allows_print_roundoff(setup):
    controls = sliding.Controls.from_settings(setup[0].settings, 20 * math.pi)
    log = """Time = 0.29999999999999999
AMI: Patch source sum(weights) min:1.0017608539299268 max:1.0017608539299316 average:1.0017608539299265
AMI: Patch target sum(weights) min:1.0017608539299268 max:1.0017608539299316 average:1.0017608539299265
"""
    evidence = sliding.ami_evidence(log, [0.3], controls)
    assert evidence["source_and_target_each_step"]


def test_exact_ancestor_transform_no_identity_fallback(setup):
    sim, geom, _, _ = setup
    path = geom.actx.results_dir / "export/placements.json"
    transform = np.array([[0, 0, 1, 100], [0, 1, 0, 200], [-1, 0, 0, 300], [0, 0, 0, 1]])
    dump_json(path, {p: transform.tolist() for p in ("case", "shaft", "rotor")})
    rotation, _ = sliding.resolve_rotation(sim, geom)
    assert rotation.origin_m == pytest.approx([0.13, 0.22, 0.29])
    assert rotation.axis == pytest.approx([1, 0, 0]) and rotation.ancestry == ("attach", "spin")
    path.unlink()
    with pytest.raises(ValueError, match="placement missing"):
        sliding.resolve_rotation(sim, geom)


@pytest.mark.parametrize("fault", ["missing", "unrelated", "multiple", "ball", "history", "limits"])
def test_bad_joint_ancestry_rejected(setup, fault):
    sim, geom, _, _ = setup
    if fault == "missing":
        geom.contract.joints.pop()
    elif fault == "unrelated":
        sim.settings["rotation_joint"] = "notSpin"
    elif fault == "multiple":
        geom.contract.joints[-1].kind = "revolute"
    elif fault == "ball":
        geom.contract.joints[0].kind = "ball"
    elif fault == "limits":
        geom.contract.joints[0].limits = (-90, 90)
    else:
        geom.contract.joints[0].drive.history = [(0, 600), (1, 700)]
    with pytest.raises(ValueError):
        sliding.resolve_rotation(sim, geom)


@pytest.mark.parametrize("drop", [200, -200, 0])
def test_signed_pressure_and_cold_fields(setup, tmp_path, drop):
    setup[2].values["pressureDropPa"] = drop
    setup[0].settings["turbulence_model"] = "kOmegaSST"
    root = tmp_path / "case"
    prepare(setup, root)
    p = (root / "0/p").read_text()
    assert f"p0 uniform {drop / 1.2:.17g}" in p
    assert "outlet { type fixedValue; value uniform 0; }" in p
    assert "internalField uniform 0;" in p
    for name in ("k", "omega"):
        assert "type inletOutlet" in (root / "0" / name).read_text()
    assert "internalField uniform 1e-6" in (root / "0/k").read_text()
    assert "internalField uniform 1;" in (root / "0/omega").read_text()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("delta_t", 0),
        ("delta_t", float("nan")),
        ("delta_t", 0.01),
        ("mesh_delta_t", 0),
        ("max_co", float("inf")),
        ("max_co", 2),
        ("end_time", 0.15),
        ("write_interval", 0.1),
        ("average_periods", 1),
        ("average_periods", 2.2),
        ("phase_bins", 0),
        ("min_samples_per_bin", True),
        ("startup_duration", 0.2),
        ("restart_interval", 0.04),
    ],
)
def test_invalid_controls(setup, key, value):
    settings = {**setup[0].settings, key: value}
    with pytest.raises(ValueError):
        sliding.Controls.from_settings(settings, 20 * math.pi)


@pytest.mark.parametrize("omega", [0, float("nan"), float("inf"), 1e-320, 1e308])
def test_unrepresentable_speed_or_period_rejected(setup, omega):
    with pytest.raises(ValueError):
        sliding.Controls.from_settings(setup[0].settings, omega)


def test_speed_consistency_and_ambiguous_pressure(setup):
    sim, geom, case, _ = setup
    _, joint = sliding.resolve_rotation(sim, geom)
    sim.settings["angular_speed"] = -20 * math.pi
    with pytest.raises(ValueError, match="inconsistent"):
        sliding.angular_speed(sim, case, joint)
    sim.inputs["pressureDropPa"] = NS(value=150, unit="Pa")
    with pytest.raises(ValueError, match="ambiguous"):
        sliding.physical_inputs(sim, case)
    sim.settings["flow_key"] = "flow"
    with pytest.raises(ValueError, match="ambiguous pressure"):
        sliding.validate_settings(sim)
    sim.settings.pop("flow_key")
    sim.settings["mass_balance_absolute_kg_s"] = 0
    with pytest.raises(ValueError, match="mass_balance_absolute"):
        sliding.validate_settings(sim)
    sim.settings["mass_balance_absolute_kg_s"] = 1e-9
    sim.settings["energy_balance_absolute_w"] = 0
    with pytest.raises(ValueError, match="energy_balance_absolute"):
        sliding.validate_settings(sim)


@pytest.mark.parametrize(
    "fault",
    [
        "zone",
        "zones",
        "pair",
        "sector",
        "wall_owner",
        "internal",
        "shared",
        "mismatch",
        "extent",
        "type",
        "unseparated",
    ],
)
def test_invalid_geometry(setup, tmp_path, fault):
    sim, geom, _, source = setup
    rotation, _ = sliding.resolve_rotation(sim, geom)
    mesh = sliding.Mesh.read(source)
    roles = {b.name: b.role for b in geom.contract.boundaries}
    pairs = sliding.machine_pairs(load_json(tmp_path / "machine.json"))
    sliding.validate_mesh(mesh, sim, rotation, roles, pairs)
    if fault == "zone":
        mesh.zones = {}
    elif fault == "zones":
        mesh.zones["other"] = np.array([20])
    elif fault == "pair":
        pairs[0]["patches"] = ["amiR", "missing"]
    elif fault == "sector":
        mesh.points[:, 1] = 0.02 + abs(mesh.points[:, 1] - 0.02)
    elif fault == "wall_owner":
        mesh.owner[mesh.patch_faces("rotorWall")[0]] = 20
    elif fault == "internal":
        mesh.neighbour[0] = 20
    elif fault == "shared":
        mesh.faces[mesh.patch_faces("amiS")[0]][0] = mesh.faces[mesh.patch_faces("amiR")[0]][0]
    elif fault == "mismatch":
        mesh.points[mesh.point_ids(mesh.patch_faces("amiS")), 2] += 0.001
    elif fault == "extent":
        pairs[0]["radial_extents_m"] = [[0.01, 0.03], [0.011, 0.03]]
    elif fault == "type":
        mesh.patches["amiS"]["type"] = "patch"
    elif fault == "unseparated":
        mesh.zones["rotorCells"] = np.arange(32)
    with pytest.raises(ValueError):
        sliding.validate_mesh(mesh, sim, rotation, roles, pairs)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("coplanarity_m", 1e-6),
        ("radial_extent_difference_m", [0.0, 1e-6]),
        ("weight_sum_range", [[0.99, 1.0], [0.94, 1.0]]),
        ("weight_sum_range", [[0.99, 1.06], [0.97, 1.0]]),
        ("weight_sum_range", [[0.99, 1.0]]),
        ("covered", False),
        ("patches", ["amiR", "amiR"]),
    ],
)
def test_machine_record_ami_pairs_gate(tmp_path, key, value):
    pairs = machine_record(tmp_path / "ok.json")
    assert sliding.machine_pairs(load_json(tmp_path / "ok.json")) == pairs
    machine_record(tmp_path / "bad.json", **{key: value})
    with pytest.raises(ValueError):
        sliding.machine_pairs(load_json(tmp_path / "bad.json"))
    with pytest.raises(ValueError, match="no ami_pairs"):
        sliding.machine_pairs({"ami_pairs": []})


def test_machine_record_defaults_beside_the_case_mesh(setup, tmp_path):
    sim = setup[0]
    mesh_dir = tmp_path / "case" / "constant" / "polyMesh"
    assert sliding.machine_record_path(sim, mesh_dir) == tmp_path / "machine.json"
    sim.settings.pop("machine_record")
    assert sliding.machine_record_path(sim, mesh_dir) == tmp_path / "case" / "machine.json"
    sim.settings["machine_record"] = "levels/{level}/machine.json"
    assert sliding.machine_record_path(sim, mesh_dir, "f1") == tmp_path / "case" / "levels/f1/machine.json"


def test_axisymmetric_sliding_stationary_wall_gate(setup):
    sim, geom, _, source = setup
    rotation, _ = sliding.resolve_rotation(sim, geom)
    mesh = sliding.Mesh.read(source)
    face_ids = mesh.patch_faces("rotorWall")
    sliding.require_axisymmetric_sliding_wall(mesh, face_ids, rotation)
    face_id = next(
        face_id
        for face_id in face_ids
        if np.ptp((mesh.points[mesh.faces[face_id]] - rotation.origin_m) @ rotation.axis) > 1e-9
    )
    mesh.points[mesh.faces[face_id][0], 0] += 1e-4
    with pytest.raises(ValueError, match="plane normal to, or cylinder coaxial"):
        sliding.require_axisymmetric_sliding_wall(mesh, face_ids, rotation)


def test_interface_cut_sector_fails_even_with_complete_vertex_rings(setup):
    sim, geom, _, mesh_dir = setup
    rotation, _ = sliding.resolve_rotation(sim, geom)
    mesh = sliding.Mesh.read(mesh_dir)
    faces = mesh.patch_faces("amiR")
    # Removing one face leaves both endpoints represented by adjacent faces;
    # a vertex-only circumference check therefore cannot detect this gap.
    assert set(mesh.point_ids(faces)) == set(mesh.point_ids(faces[1:]))
    sliding.require_annular_boundary(mesh, faces, rotation)
    with pytest.raises(ValueError, match="full-annulus"):
        sliding.require_annular_boundary(mesh, faces[1:], rotation)


def test_startup_period_phase_and_signed_energy_reduction(setup):
    sim, geom, case, _ = setup
    rotation, joint = sliding.resolve_rotation(sim, geom)
    c = sliding.Controls.from_settings(sim.settings, sliding.angular_speed(sim, case, joint))
    raw = history(c)
    raw["torque"][raw["time"] < 0.1 - 1e-12] = 1000
    result = sliding.reduce_history(raw, c, rotation, sliding.physical_inputs(sim, case))
    assert result["window"]["start"] == pytest.approx(0.1)
    assert result["means"]["extracted_torque"] == pytest.approx(0.1)
    assert result["means"]["extracted_power"] == pytest.approx(2 * math.pi)
    assert result["means"]["mass_flow"] == pytest.approx(0.12)
    assert result["means"]["energy_balance"] == pytest.approx(0, abs=1e-10)
    assert result["phase_averages"]["torque"] == pytest.approx([0.1] * 8)
    assert np.min(result["window"]["samples_per_bin_per_period"]) >= 12
    raw["mass_in"] *= -1
    raw["mass_out"] *= -1
    assert sliding.reduce_history(raw, c, rotation, sliding.physical_inputs(sim, case))["means"][
        "mass_flow"
    ] == pytest.approx(-0.12)


@pytest.mark.parametrize("fault", ["column", "gap", "short", "nonfinite", "duplicate", "sparse", "overflow"])
def test_missing_histories_fail_closed(setup, fault):
    sim, geom, case, _ = setup
    rotation, joint = sliding.resolve_rotation(sim, geom)
    c = sliding.Controls.from_settings(sim.settings, sliding.angular_speed(sim, case, joint))
    raw = history(c)
    if fault == "column":
        del raw["energy_out"]
    elif fault == "gap":
        raw = {k: np.delete(v, 110) for k, v in raw.items()}
    elif fault == "short":
        raw = {k: v[:-5] for k, v in raw.items()}
    elif fault == "nonfinite":
        raw["torque"][150] = math.nan
    elif fault == "duplicate":
        raw["time"][150] = raw["time"][149]
    elif fault == "sparse":
        c = replace(c, min_samples_per_bin=13, delta_t=0.1 / (8 * 13))
    elif fault == "overflow":
        raw["torque"][:] = 1e308
    with np.errstate(over="ignore", invalid="ignore"), pytest.raises(ValueError):
        sliding.reduce_history(raw, c, rotation, sliding.physical_inputs(sim, case))


def test_optional_momentum_transport_survives_a_physical_energy_refusal(setup, tmp_path):
    sim = setup[0]
    ordinary = tmp_path / "ordinary"
    prepare(setup, ordinary)
    assert sliding.TRANSPORT_COLUMN not in (ordinary / "slidingSupport/slidingHistory.C").read_text()
    sim.settings["record_momentum_transport"] = "true"
    with pytest.raises(ValueError, match="record_momentum_transport"):
        prepare(setup, tmp_path / "invalid")
    sim.settings["record_momentum_transport"] = True
    case = tmp_path / "instrumented"
    info = prepare(setup, case)
    assert info["record_momentum_transport"] is True
    assert sliding.TRANSPORT_COLUMN in (case / "slidingSupport/slidingHistory.C").read_text()
    checked(case)
    synthetic_solve(case, info)
    with pytest.raises(ValueError, match="history columns"):
        sliding.postflight(case, sim, info)
    history_file = case / "postProcessing/sliding/history.csv"
    with history_file.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        row[sliding.TRANSPORT_COLUMN] = -1.75
    def write_rows():
        with history_file.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=(*sliding.HISTORY_COLUMNS, sliding.TRANSPORT_COLUMN))
            writer.writeheader()
            writer.writerows(rows)
    write_rows()
    result = sliding.postflight(case, sim, info)
    assert result["period_means"][sliding.TRANSPORT_COLUMN] == pytest.approx([-1.75, -1.75])
    assert result["conservation"]["mechanical_energy_balance"]["ok"]
    controls = sliding.Controls(**info["controls"])
    for row in rows:
        row["energy_out"] = float(row["energy_out"]) + 1.75
        elapsed = float(row["time"]) - controls.average_start
        row["kinetic_energy"] = 1 + 2 * elapsed - 3 * max(0, elapsed - controls.period)
    write_rows()
    with pytest.raises(ValueError, match="conservation checks failed"):
        sliding.postflight(case, sim, info)
    diagnostic = load_json(case / "momentum-transport.json")
    assert diagnostic["period_mean_transport_power"] == pytest.approx([-1.75, -1.75])
    assert diagnostic["period_mean_kinetic_storage_power"] == pytest.approx([2, -1])
    assert diagnostic["period_mean_power_before_storage"] == pytest.approx([-1.75, -1.75])
    assert diagnostic["period_mean_physical_energy_balance"] == pytest.approx([-3.75, -0.75])
    assert diagnostic["history_sha256"] == sliding.sha256_file(history_file)


def test_ami_refusal_keeps_transport_only_for_complete_matching_history(setup, tmp_path):
    sim = setup[0]
    sim.settings["record_momentum_transport"] = True
    root = tmp_path / "case"
    info = prepare(setup, root)
    checked(root)
    synthetic_solve(root, info)
    log = root / "log.pimpleFoam"
    log.write_text(log.read_text().replace("sum(weights) min:1", "sum(weights) min:0.8", 1))
    csv_path = root / "postProcessing/sliding/history.csv"
    baseline = csv_path.read_text().splitlines()
    rows = [baseline[0] + "," + sliding.TRANSPORT_COLUMN, *[row + ",-1.75" for row in baseline[1:]]]
    diagnostic = root / "momentum-transport.json"
    with pytest.raises(ValueError, match="AMI uncovered/poorly weighted interface") as original:
        sliding.postflight(root, sim, info)
    assert not diagnostic.exists()

    csv_path.write_text("\n".join(rows) + "\n")
    with pytest.raises(ValueError) as complete:
        sliding.postflight(root, sim, info)
    assert str(complete.value) == str(original.value)
    signed = load_json(diagnostic)
    assert signed["history_sha256"] == sliding.sha256_file(csv_path)
    assert signed["period_mean_transport_power"] == pytest.approx([-1.75, -1.75])
    assert signed["period_mean_physical_energy_balance"] == pytest.approx([0, 0], abs=1e-12)

    # A missing row outside the averaging window still invalidates the native trace.
    csv_path.write_text("\n".join([rows[0], *rows[2:]]) + "\n")
    with pytest.raises(ValueError) as truncated:
        sliding.postflight(root, sim, info)
    assert str(truncated.value) == str(original.value)
    assert not diagnostic.exists()
    csv_path.unlink()
    with pytest.raises(ValueError) as absent:
        sliding.postflight(root, sim, info)
    assert str(absent.value) == str(original.value)
    assert not diagnostic.exists()


def test_synthetic_postflight_and_exact_restart(setup, tmp_path):
    root = tmp_path / "case"
    setup[0].settings.update(mass_balance_tolerance="0.02", energy_balance_tolerance="0.05")
    info = prepare(setup, root)
    checked(root)
    synthetic_solve(root, info)
    result = sliding.postflight(root, setup[0], info)
    assert result["status"] == "ok" and not result["qualified"]
    assert result["evidence"]["motion_max_error_m"] < 1e-14
    assert result["conservation"]["mass_balance"]["value"] == 0
    assert result["conservation"]["mass_balance"]["absolute_value_kg_s"] == 0
    assert result["conservation"]["mechanical_energy_balance"]["value"] < 1e-14
    assert result["conservation"]["mechanical_energy_balance"]["absolute_value_w"] < 1e-14
    sim = setup[0]
    sim.settings.update(restart_case=str(root), restart_time=0.3, end_time=0.6)
    resumed = prepare(setup, tmp_path / "resume")
    assert resumed["restart"]["source_case"] == str(root)
    assert resumed["start_phase"]["absolute_angle_rad"] == pytest.approx(math.pi / 6 + 6 * math.pi)
    assert "startTime 0.29999999999999999" in (tmp_path / "resume/system/controlDict").read_text()
    assert (tmp_path / "resume/constant/polyMesh/points0").read_bytes() == (
        root / "constant/polyMesh/points0"
    ).read_bytes()
    (tmp_path / "resume/log.checkMesh.pre").write_text("Mesh OK.\nEnd\n")
    synthetic_solve(tmp_path / "resume", resumed)
    result = sliding.postflight(tmp_path / "resume", sim, resumed)
    assert result["window"]["start"] == pytest.approx(0.4)
    assert result["window"]["end"] == pytest.approx(0.6)


@pytest.mark.parametrize("adapter_pin", [
    "f08771ae2625b5a9f427444bc2490c3534380d9d9f65f0cf364681079cd9354c",
    "f1d8bacb54c88bc3da39d00002772a6590f5bc0fd8bb115ba5af5d0a56ff2aa6",
    "ff3caf2076d73b042a41f05dda438e60b7cd9caef02303fe8aa4b5655d8426d4",
    "72274a5433284e9d5e88772422611537e9788c85ad7b5eebe160259d270e8d71",
])
def test_pre_rollout_restart_requires_matching_inputs_and_adapter(setup, tmp_path, adapter_pin):
    source = tmp_path / "source"
    current = prepare(setup, source)
    checked(source)
    synthetic_solve(source, current)
    sliding.postflight(source, setup[0], current)
    manifest = source / "phase-state.json"
    sealed = load_json(manifest)
    previous = dict(current["problem"], adapter_sha256=adapter_pin)
    sealed["identity"] = sliding.digest(previous)
    dump_json(manifest, sealed)
    setup[0].settings.update(restart_case=str(source), restart_time=0.3, end_time=0.6)
    assert prepare(setup, tmp_path / "previous")["restart"]["time"] == pytest.approx(0.3)
    for altered in (
        dict(previous, mesh={**previous["mesh"], "points": "different"}),
        dict(previous, rotation={**previous["rotation"], "rest_angle_rad": 0}),
        dict(previous, physical={**previous["physical"], "fluidDensity": 2}),
        dict(previous, omega=0),
        dict(previous, adapter_sha256="unknown"),
    ):
        sealed["identity"] = sliding.digest(altered)
        dump_json(manifest, sealed)
        with pytest.raises(ValueError, match="restart identity differs"):
            prepare(setup, tmp_path / "rejected")


def test_nonintegral_restart_rejects_motion_phase_reset(setup, tmp_path):
    source = tmp_path / "source"
    info = prepare(setup, source)
    checked(source)
    synthetic_solve(source, info)
    sliding.postflight(source, setup[0], info)
    manifest = load_json(source / "phase-state.json")
    state = next(s for s in manifest["states"] if math.isclose(s["time"], 0.28, abs_tol=1e-12))
    sim = setup[0]
    sim.settings.update(restart_case=str(source), restart_time=state["time"], end_time=0.6)
    root = tmp_path / "resume"
    resumed = prepare(setup, root)
    controls = sliding.Controls(**resumed["controls"])
    rotation = sliding.Rotation(**resumed["rotation"])
    assert resumed["start_phase"]["absolute_angle_rad"] == pytest.approx(math.pi / 6 + controls.omega * state["time"])
    assert not math.isclose(resumed["start_phase"]["phase_rad"], math.pi / 6, abs_tol=1e-6)
    (root / "log.checkMesh.pre").write_text("Mesh OK.\nEnd\n")
    synthetic_solve(root, resumed)
    result = sliding.postflight(root, sim, resumed)
    assert result["window"]["start"] == pytest.approx(0.3)
    assert result["window"]["end"] == pytest.approx(0.5)
    mesh = sliding.Mesh.read(root / "constant/polyMesh")
    moving = mesh.moving_points(resumed["cell_zone"])
    for checkpoint in root.glob("*/polyMesh/points"):
        try:
            time = float(checkpoint.parts[-3])
        except ValueError:
            continue
        if time > controls.start_time:
            write_points(
                checkpoint,
                sliding.rotate_points(mesh.points, rotation, controls.omega * (time - controls.start_time), moving),
            )
    with pytest.raises(ValueError, match="exact joint rotation"):
        sliding.postflight(root, sim, resumed)


@pytest.mark.parametrize("fault", ["missing", "phase", "field", "points", "motion", "time"])
def test_restart_phase_cannot_be_guessed(setup, tmp_path, fault):
    root = tmp_path / "case"
    info = prepare(setup, root)
    checked(root)
    synthetic_solve(root, info)
    sliding.postflight(root, setup[0], info)
    manifest = root / "phase-state.json"
    state = load_json(manifest)
    last = state["states"][-1]["time_name"]
    if fault == "missing":
        manifest.unlink()
    elif fault == "phase":
        state["states"][-1]["absolute_angle_rad"] = 0
        dump_json(manifest, state)
    elif fault == "field":
        (root / last / "U").write_text("changed")
    elif fault == "points":
        (root / "constant/polyMesh/points0").unlink()
    elif fault == "motion":
        (root / "constant/dynamicMeshDict").write_text("changed")
    setup[0].settings.update(restart_case=str(root), restart_time=0.301 if fault == "time" else 0.3, end_time=0.6)
    with pytest.raises(ValueError):
        prepare(setup, tmp_path / "resume")


@pytest.mark.parametrize(
    "fault",
    [
        "ami",
        "weights",
        "motion",
        "steady",
        "cfl",
        "mesh_cfl",
        "missing_mesh_cfl",
        "mesh",
        "history",
        "wall",
        "conservation",
        "library",
    ],
)
def test_postflight_requires_real_artifacts(setup, tmp_path, fault):
    root = tmp_path / "case"
    info = prepare(setup, root)
    checked(root)
    synthetic_solve(root, info)
    log = root / "log.pimpleFoam"
    if fault in ("ami", "weights", "steady", "cfl", "mesh_cfl", "missing_mesh_cfl"):
        a, b = {
            "ami": ("Patch target", "absent"),
            "weights": ("min:1", "min:0"),
            "steady": ("Exec : pimpleFoam", "Exec : simpleFoam"),
            "cfl": ("max: 0.2", "max: 2"),
            "mesh_cfl": ("Mesh Courant Number mean: 0.1 max: 0.15", "Mesh Courant Number mean: 0.1 max: 2"),
            "missing_mesh_cfl": ("Mesh Courant Number mean: 0.1 max: 0.15\n", ""),
        }[fault]
        log.write_text(log.read_text().replace(a, b))
    elif fault == "motion":
        for p in root.glob("*/polyMesh/points"):
            if p.parts[-3] == "constant":
                continue
            shutil.copyfile(root / "constant/polyMesh/points", p)
    elif fault == "mesh":
        (root / "log.checkMesh.post").write_text("Failed 1 mesh checks.")
    elif fault == "library":
        (root / "lib/libopencadSlidingHistory.so").unlink()
    elif fault == "history":
        (root / "postProcessing/sliding/history.csv").unlink()
    else:
        path = root / "postProcessing/sliding/history.csv"
        with path.open() as stream:
            rows = list(csv.reader(stream))
        col = rows[0].index("wall_error" if fault == "wall" else "mass_out")
        for row in rows[1:]:
            row[col] = "1"
        with path.open("w", newline="") as stream:
            csv.writer(stream).writerows(rows)
    with pytest.raises((ValueError, OSError)):
        sliding.postflight(root, setup[0], info)
    assert not (root / "phase-state.json").exists()


def test_steady_adapter_rejects_transient_before_runtime(setup, monkeypatch):
    monkeypatch.setattr(openfoam.runtime, "detect", lambda: pytest.fail("steady dispatch reached runtime"))
    result = openfoam.run(setup[0], [], setup[1], {})
    assert result["status"] == "failed" and "steady-MRF" in result["error"]


def test_time_step_period_study_retains_provenance(setup):
    sim, geom, case, _ = setup
    rotation, joint = sliding.resolve_rotation(sim, geom)
    base = sliding.Controls.from_settings(sim.settings, sliding.angular_speed(sim, case, joint))
    base = replace(base, delta_t=0.00025, end_time=0.5, average_periods=4)
    controls = sliding.temporal_controls(base, {"time_steps": [0.001, 0.0005, 0.00025], "period_counts": [2, 4]})
    runs = []
    for i, control in enumerate(controls):
        reduction = sliding.reduce_history(history(control), control, rotation, sliding.physical_inputs(sim, case))
        runs.append(
            {
                **reduction,
                "controls": sliding.asdict(control),
                "status": "ok",
                "identity": "same-physical-problem",
                "case_key": str(i),
                "restart": None,
                "evidence": {
                    "motion_max_error_m": 0,
                    "ami": {"source_and_target_each_step": True},
                    "phase_manifest_sha256": "synthetic",
                    "raw_files": {"synthetic": "hash"},
                    "max_delta_t": control.delta_t,
                    "max_co": 0.2,
                    "max_mesh_co": 0.15,
                },
            }
        )
    study = sliding.temporal_study(runs, "mass_flow", controls, 0.05)
    assert study["resolved"] and len(study["runs"]) == 6
    assert study["u_time_step"] == 0 and study["u_period"] < 1e-14
    assert study["runs"][-1]["controls"]["average_periods"] == 4
    assert study["runs"][-1]["window"]["start"] == pytest.approx(0.1)
    assert not sliding.temporal_study(runs[:-1], "mass_flow", controls, 0.05)["resolved"]
    runs[-1]["controls"]["max_co"] = 0.25
    assert not sliding.temporal_study(runs, "mass_flow", controls, 0.05)["resolved"]
    runs[-1]["controls"]["max_co"] = base.max_co
    runs[-1]["evidence"]["max_delta_t"] = 0.001
    assert not sliding.temporal_study(runs, "mass_flow", controls, 0.05)["resolved"]
    runs[-1]["evidence"]["max_delta_t"] = base.delta_t
    del runs[-1]["evidence"]["max_mesh_co"]
    assert not sliding.temporal_study(runs, "mass_flow", controls, 0.05)["resolved"]
    runs[-1]["evidence"]["max_mesh_co"] = 0.15
    del runs[-1]["evidence"]["ami"]
    assert not sliding.temporal_study(runs, "mass_flow", controls, 0.05)["resolved"]
    runs[-1]["evidence"]["ami"] = {"source_and_target_each_step": True}
    runs[-1]["identity"] = "different-mesh"
    assert not sliding.temporal_study(runs, "mass_flow", controls, 0.05)["resolved"]


def test_adapter_run_uses_distinct_commands_and_fails_without_evidence(setup, tmp_path, monkeypatch):
    commands = []
    monkeypatch.setattr(sliding.runtime, "detect", lambda: "fake")
    monkeypatch.setattr(sliding.runtime, "has_image", lambda *args: True)

    def execute(root, script, name, **kwargs):
        commands.append(script)
        if name == "Allpre":
            checked(root)
        else:
            synthetic_solve(root, load_json(root / "sliding-case.json"))
        return {"code": 0, "runtime": "synthetic-test"}

    monkeypatch.setattr(sliding, "execute", execute)
    sim, geom, case, _ = setup
    obs = [NS(id="mass", quantity="mass_flow", unit="kg/s", case="run")]
    result = sliding.run(sim, obs, geom, {"run": case})
    assert result["status"] == "ok", result
    assert not result["observables"]["mass"]["resolved"]
    assert "createPatch" not in commands[0] and "checkMesh -constant" in commands[0]
    assert "pimpleFoam > log.pimpleFoam" in commands[1]
    assert "wmake libso slidingSupport" in commands[1]
    assert all("simpleFoam" not in command for command in commands)
    monkeypatch.setattr(sliding, "execute", lambda *args, **kw: {"code": 0})
    result = sliding.run(sim, obs, geom, {"run": case})
    assert result["status"] == "failed" and result["observables"] == {}
    monkeypatch.setattr(sliding, "execute", lambda *args, **kw: (_ for _ in ()).throw(RuntimeError("runtime lost")))
    result = sliding.run(sim, obs, geom, {"run": case})
    assert result["status"] == "failed" and "runtime lost" in result["error"]


def test_no_native_runtime_is_reported_honestly(setup, monkeypatch):
    monkeypatch.setattr(sliding.runtime, "detect", lambda: None)
    result = sliding.run(setup[0], [], setup[1], {"run": setup[2]})
    assert result["status"] == "unavailable" and "no real pimpleFoam" in result["reason"]


@pytest.mark.parametrize("fault", ["missing_ref", "angle", "nonrigid", "axis"])
def test_rest_phase_requires_exported_frame_evidence(setup, fault):
    sim, geom, _, _ = setup
    spin = geom.contract.joints[0]
    if fault == "missing_ref":
        spin.child_frame.ref = None
    elif fault == "angle":
        spin.angle = 30.001  # within a normal geometry tolerance, but not an exact phase
    else:
        path = geom.actx.results_dir / "export/placements.json"
        matrices = load_json(path)
        matrices["shaft"][0][0] = 2 if fault == "nonrigid" else -1
        dump_json(path, matrices)
    with pytest.raises(ValueError):
        sliding.resolve_rotation(sim, geom)


def test_interface_needs_opposite_face_normals(setup, tmp_path):
    sim, geom, _, mesh_dir = setup
    mesh = sliding.Mesh.read(mesh_dir)
    roles = {b.name: b.role for b in geom.contract.boundaries}
    pairs = sliding.machine_pairs(load_json(tmp_path / "machine.json"))
    rotation, _ = sliding.resolve_rotation(sim, geom)
    face = mesh.patch_faces("amiS")[0]
    mesh.faces[face] = mesh.faces[face][::-1]
    with pytest.raises(ValueError, match="face one way"):
        sliding.validate_mesh(mesh, sim, rotation, roles, pairs)
    for face in mesh.patch_faces("amiS")[1:]:
        mesh.faces[face] = mesh.faces[face][::-1]
    with pytest.raises(ValueError, match="opposite-normal"):
        sliding.validate_mesh(mesh, sim, rotation, roles, pairs)


def test_reverse_rotation_preserves_torque_power_and_pressure_signs(setup):
    sim, geom, case, _ = setup
    geom.contract.joints[0].drive.speed = -600
    rotation, joint = sliding.resolve_rotation(sim, geom)
    controls = sliding.Controls.from_settings(sim.settings, sliding.angular_speed(sim, case, joint))
    raw = history(controls)
    raw["torque"] *= -1
    raw["mass_in"] *= -1
    raw["mass_out"] *= -1
    raw["pt_in"][:] = 200
    raw["pt_out"][:] = 50
    reduced = sliding.reduce_history(raw, controls, rotation, sliding.physical_inputs(sim, case))
    assert reduced["means"]["extracted_torque"] == pytest.approx(-0.1)
    assert reduced["means"]["extracted_power"] == pytest.approx(2 * math.pi)
    assert reduced["means"]["mass_flow"] == pytest.approx(-0.12)
    assert reduced["means"]["total_pressure_drop"] == pytest.approx(150)
    assert reduced["histories"]["absolute_angle_rad"][-1] == pytest.approx(math.pi / 6 - 6 * math.pi)


@pytest.mark.parametrize(
    "key,value",
    [("fluidDensity", 0), ("fluidViscosity", float("nan")), ("reservoirPressure", 0), ("reservoirTemperature", -1)],
)
def test_nonphysical_cold_inputs_rejected(setup, tmp_path, key, value):
    setup[0].inputs[key].value = value
    with pytest.raises(ValueError):
        prepare(setup, tmp_path / "case")
    assert not (tmp_path / "case").exists()


def test_preflight_rejects_unpaired_ami_and_changed_wall_bcs(setup, tmp_path):
    root = tmp_path / "case"
    info = prepare(setup, root)
    checked(root)
    path = root / "constant/polyMesh/boundary"
    correct = path.read_text()
    path.write_text(correct.replace("neighbourPatch amiS", "neighbourPatch missing"))
    with pytest.raises(ValueError, match="reciprocal"):
        sliding.preflight(root, setup[0], info)
    path.write_text(correct.replace("transform noOrdering", "transform rotational"))
    with pytest.raises(ValueError, match="sector transforms"):
        sliding.preflight(root, setup[0], info)
    path.write_text(correct)
    u = root / "0/U"
    u.write_text(u.read_text().replace("movingWallVelocity", "noSlip"))
    with pytest.raises(ValueError, match="dictionary changed"):
        sliding.preflight(root, setup[0], info)


def simulation_payload(setup):
    sim = setup[0]
    return {
        "id": sim.id,
        "physics": sim.physics,
        "solver": sim.solver,
        "bodies": sim.bodies,
        "settings": copy.deepcopy(sim.settings),
        "refinement": [1.0],
        "cases": ["run"],
        "outputs": ["mass"],
        "inputs": {
            k: {"value": v.value, "unit": v.unit, "provenance": "defaulted", "rationale": "synthetic test"}
            for k, v in sim.inputs.items()
        },
    }


def test_dispatch_and_simulation_schema_separate_steady_and_transient(setup):
    from opencad.assembly.simulate import adapter
    from opencad.schemas import Simulation
    from opencad.sim import MESHED
    from opencad.sim.reduced import docs

    data = simulation_payload(setup)
    sim = Simulation.model_validate(data)
    assert adapter(sim.solver) is sliding
    assert adapter("openfoam") is openfoam
    assert "openfoam_sliding" in MESHED
    assert "openfoam_sliding" in docs() and "min_samples_per_bin" in docs()
    for key, value in (("solver", "openfoam"), ("physics", "cfd_steady")):
        with pytest.raises(ValueError):
            Simulation.model_validate({**data, key: value})
    for key, value in (("max_co", 2), ("delta_t", float("nan")), ("rotating_cell_zone", "")):
        with pytest.raises(ValueError):
            Simulation.model_validate({**data, "settings": {**data["settings"], key: value}})


def test_study_cli_passes_temporal_controls_and_rejects_invalid_dry_run(setup, tmp_path, monkeypatch, capsys):
    from opencad.assembly import AsmCtx, simulate
    from opencad.schemas import ObservableSpec, Simulation
    from opencad.sim import azure_cfd, cli

    sim = Simulation.model_validate(simulation_payload(setup))
    obs = ObservableSpec(id="mass", quantity="mass_flow", unit="kg/s", averaging="time_averaged", case="run")
    setup[2].id = "run"
    contract = NS(simulations=[sim], operating_cases=[setup[2]], observables=[obs])
    actx = NS(contract=contract, results_dir=setup[1].actx.results_dir)
    monkeypatch.setattr(AsmCtx, "load", lambda *args, **kwargs: actx)
    monkeypatch.setattr(simulate, "Geometry", lambda _: setup[1])
    monkeypatch.setattr(sliding.runtime, "detect", lambda: pytest.fail("dry-run reached native execution"))
    previews = []

    def preview(s, obs, geom, cases, *, dry_run=False):
        """The CLI's dry run goes to the managed dispatch; preview the case the worker would prepare with the adapter's own dry run."""
        assert dry_run
        previews.append(s.settings)
        return sliding.run(s, obs, geom, cases, dry_root=tmp_path / f"dry-{len(previews)}")

    monkeypatch.setattr(azure_cfd, "dispatch", preview)
    args = [
        "study",
        "synthetic",
        "transient",
        "--case",
        "run",
        "--dry-run",
        "--set",
        "time_steps=[0.002,0.001]",
        "--set",
        "period_counts=[2]",
    ]
    assert cli.main(args) == 0
    assert previews[0]["time_steps"] == [0.002, 0.001] and previews[0]["period_counts"] == [2]
    out = capsys.readouterr().out
    assert "delta_t=0.002" in out and "delta_t=0.001" in out
    assert not (actx.results_dir / "sim.dry-run").exists()
    sim.settings["machine_record"] = str(tmp_path / "missing.json")
    assert cli.main(args) == 1
    assert "error:" in capsys.readouterr().err


def test_assembly_contract_and_linter_accept_only_declared_transient_controls(setup):
    from test_sim_openfoam import CONTRACT

    from opencad.assembly.report import validation_basis
    from opencad.contract import lint_assembly
    from opencad.schemas import AssemblyContract

    data = copy.deepcopy(CONTRACT)
    sim = simulation_payload(setup)
    sim["settings"]["fluid"] = "fluid"
    sim["bodies"] = ["fluid", "rotor"]
    data["simulations"] = [sim]
    data["operating_cases"] = [{"id": "run", "values": {"pressureDropPa": 200}}]
    data["observables"] = [
        {
            "id": "mass",
            "quantity": "mass_flow",
            "unit": "kg/s",
            "simulation": sim["id"],
            "case": "run",
            "averaging": "time_averaged",
        }
    ]
    spin = data["joints"][0]
    spin["drive"]["speed"] = 600
    spin["parent_frame"]["ref"] = spin["child_frame"]["ref"] = [1, 0, 0]
    data["boundaries"] += [
        {
            "name": n,
            "role": "interface",
            "body": "fluid",
            "select": "cylinder",
            "point": [0, 0, 15],
            "direction": [0, 0, 1],
            "radius": 20,
        }
        for n in ("amiR", "amiS")
    ]
    # This existing fixture deliberately has no drafted part designs. Its part
    # intent lint is unrelated; the transient simulation itself must lint cleanly.
    assert not [p for p in lint_assembly(AssemblyContract.model_validate(data))[0] if p.startswith("simulation ")]
    envelope = [{"solver": "openfoam", "quantity": "mass_flow"}]
    assert validation_basis("openfoam_sliding", "mass_flow", envelope).startswith("unvalidated:")
    for key, value in (("end_time", 0.2), ("angular_speed", 1), ("rotation_joint", "fluidFixed")):
        invalid = copy.deepcopy(data)
        invalid["simulations"][0]["settings"][key] = value
        with pytest.raises(ValueError):
            AssemblyContract.model_validate(invalid)
    data["observables"][0]["quantity"] = "temperature"
    with pytest.raises(ValueError, match="unsupported sliding observable"):
        AssemblyContract.model_validate(data)


def passing(sim, **changes):
    """The blade-passing policy (the default): 4 passings per 0.1 s revolution, 5 steps each, so delta_t = 5 ms."""
    for key in ("time_step_policy", "delta_t", "max_co"):
        sim.settings.pop(key)
    defaults = {
        "steps_per_passing": 5,
        "passing_count": 4,
        "end_time": 0.4,
        "write_interval": 0.1,
        "startup_periods": 2,
    }
    sim.settings.update({**defaults, **changes})


def passing_solve(root, info, iterations=3):
    """synthetic_solve with only the kept checkpoints and one converged PIMPLE outer loop per step."""
    synthetic_solve(root, info)
    kept = sliding.kept_checkpoints(sliding.Controls(**info["controls"]))
    for directory in list(root.iterdir()):
        try:
            time = float(directory.name)
        except ValueError:
            continue
        if time > 0 and not any(math.isclose(time, k) for k in kept):
            shutil.rmtree(directory)
    log = (root / "log.pimpleFoam").read_text().replace("max: 0.2\n", "max: 12.5\n")
    log = log.replace("max: 0.15\n", f"max: 7.5\nPIMPLE: converged in {iterations} iterations\n")
    (root / "log.pimpleFoam").write_text(log.replace("End\n", "ExecutionTime = 9 s  ClockTime = 10 s\nEnd\n"))


def write_field(path, values, *, binary, boundary=""):
    values = np.asarray(values, float)
    kind = "scalar" if values.ndim == 1 else "vector"
    form = "binary" if binary else "ascii"
    head = (
        f'FoamFile {{ version 2.0; format {form}; arch "LSB;label=32;scalar=64"; class vol{kind.title()}Field; '
        f"object {path.name}; }}\ndimensions [0 1 -1 0 0 0 0];\ninternalField nonuniform List<{kind}> {len(values)}\n"
    )
    if binary:
        body = b"(" + values.astype("<f8").tobytes() + b")"
    else:
        rows = [
            format(v, ".17g") if kind == "scalar" else "(" + " ".join(format(x, ".17g") for x in v) + ")"
            for v in values
        ]
        body = ("(\n" + "\n".join(rows) + "\n)").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head.encode() + body + f";\nboundaryField {{ {boundary} }}\n".encode())


def steady_case(root, mesh, *, omega=600 * math.tau / 60, axis="(0 0 1)", origin="(0.01 0.02 0.03)", p0=200 / 1.2):
    """A steady MRF case on the sliding mesh's own files: binary U, ASCII p, as the steady route writes them."""
    poly = root / "constant/polyMesh"
    poly.mkdir(parents=True)
    for name in sliding.MESH_FILES:
        shutil.copyfile(mesh / name, poly / name)
    foam(
        root / "constant/MRFProperties",
        f"MRF1 {{ cellZone rotorCells; active yes; nonRotatingPatches (statorWall); origin {origin}; "
        f"axis {axis}; omega {omega:.9f}; }}",
    )
    foam(root / "constant/transportProperties", "transportModel Newtonian; nu [0 2 -1 0 0 0 0] 1.5e-05;")
    foam(root / "constant/turbulenceProperties", "simulationType laminar;")
    velocity = np.arange(96, dtype=float).reshape(32, 3) / 7
    pressure = np.linspace(0, 166, 32)
    write_field(root / "100/U", velocity, binary=True)
    write_field(
        root / "100/p", pressure, binary=False, boundary=f"inlet {{ type totalPressure; p0 uniform {p0:.9g}; }}"
    )
    return velocity, pressure


def test_momentum_scheme_is_exposed_and_numerical_loss_is_not_dissipation(setup, tmp_path):
    sim, _, case, _ = setup
    default = tmp_path / "default"
    prepare(setup, default)
    schemes = (default / "system/fvSchemes").read_text()
    assert "div(phi,U) Gauss linearUpwind grad(U);" in schemes
    sim.settings["momentum_scheme"] = "upwind"
    prepare(setup, tmp_path / "upwind")
    assert "div(phi,U) Gauss upwind;" in (tmp_path / "upwind/system/fvSchemes").read_text()
    sim.settings["momentum_scheme"] = "limitedLinear"
    with pytest.raises(ValueError, match="momentum_scheme"):
        prepare(setup, tmp_path / "rejected")
    sim.settings["momentum_scheme"] = "linearUpwind"
    info = load_json(default / "sliding-case.json")
    controls = sliding.Controls(**info["controls"])
    rotation = sliding.Rotation(**info["rotation"])
    physical = sliding.physical_inputs(sim, case)
    plain = sliding.reduce_history(history(controls), controls, rotation, physical)
    assert plain["numerical_kinetic_energy_loss"]["available"] is False
    assert plain["numerical_kinetic_energy_loss"]["value_w"] is None
    recorded_history = history(controls)
    recorded_history[sliding.TRANSPORT_COLUMN] = np.full_like(recorded_history["time"], 1.25)
    recorded = sliding.reduce_history(recorded_history, controls, rotation, physical)
    loss = recorded["numerical_kinetic_energy_loss"]
    assert loss["available"] is True and loss["value_w"] == pytest.approx(1.25)
    assert recorded["means"]["dissipation"] != pytest.approx(loss["value_w"])


def test_passing_policy_is_the_default_large_fixed_step(setup, tmp_path):
    sim = setup[0]
    passing(sim)
    info = prepare(setup, tmp_path / "case")
    c = sliding.Controls(**info["controls"])
    assert c.policy == "passing" and c.delta_t == pytest.approx(0.005) and c.write_steps == 20
    control = (tmp_path / "case/system/controlDict").read_text()
    assert "deltaT 0.0050000000000000001; adjustTimeStep no;" in control
    assert "writeControl timeStep; writeInterval 20; purgeWrite 2;" in control and "maxCo" not in control
    assert "ddtSchemes { default backward; }" in (tmp_path / "case/system/fvSchemes").read_text()
    solution = (tmp_path / "case/system/fvSolution").read_text()
    assert "nOuterCorrectors 40;" in solution and "residualControl" in solution
    assert "p { tolerance 1e-4; relTol 0; }" in solution and "fields { p 0.3; pFinal 1; }" in solution
    assert info["solver_max_co"] is None and info["initial_delta_t"] == pytest.approx(0.005)
    assert sliding.kept_checkpoints(c) == pytest.approx([0.3, 0.4])
    assert sliding.kept_checkpoints(replace(c, checkpoints=9)) == pytest.approx([0.1, 0.2, 0.3, 0.4])


@pytest.mark.parametrize(
    "change, message",
    [
        ({"delta_t": 0.004}, "delta_t disagrees"),
        ({"steps_per_passing": 0}, "steps_per_passing"),
        ({"write_interval": 0.0125}, "write_interval"),
        ({"end_time": 0.41}, "whole number"),
        ({"max_outer_correctors": 1}, "max_outer_correctors"),
        ({"checkpoints": 0}, "checkpoints"),
        ({"mesh_delta_t": 0.001}, "mesh_delta_t"),
        ({"startup_periods": 1, "end_time": 0.3}, "cold start must exclude 2 revolutions"),
        ({"time_step_policy": "adaptive"}, "time_step_policy"),
    ],
)
def test_passing_policy_refusals(setup, tmp_path, change, message):
    passing(setup[0], **change)
    with pytest.raises(ValueError, match=message):
        prepare(setup, tmp_path / "case")


def test_passing_count_must_be_the_machine_records_largest_blade_count(setup, tmp_path):
    sim = setup[0]
    passing(sim)
    record = load_json(tmp_path / "machine.json")
    dump_json(tmp_path / "machine.json", {**record, "rows": [{"blade_count": 3}, {"blade_count": 7}]})
    with pytest.raises(ValueError, match="largest blade count 7"):
        prepare(setup, tmp_path / "case")
    dump_json(tmp_path / "machine.json", {**record, "rows": [{"blade_count": 3}, {"blade_count": 4}]})
    assert prepare(setup, tmp_path / "ok")["controls"]["passing_count"] == 4


def test_courant_policy_stays_available(setup, tmp_path):
    info = prepare(setup, tmp_path / "case")
    assert info["controls"]["policy"] == "courant"
    assert "Euler" in (tmp_path / "case/system/fvSchemes").read_text()
    assert "residualControl" not in (tmp_path / "case/system/fvSolution").read_text()
    setup[0].settings["max_co"] = 2
    with pytest.raises(ValueError, match="max_co"):
        prepare(setup, tmp_path / "bad")


def test_passing_postflight_converged_steps_sparse_checkpoints_and_periodic_window(setup, tmp_path):
    sim = setup[0]
    passing(sim)
    root = tmp_path / "case"
    info = prepare(setup, root)
    checked(root)
    passing_solve(root, info)
    result = sliding.postflight(root, sim, info)
    evidence = result["evidence"]
    assert result["status"] == "ok" and evidence["state_times"] == pytest.approx([0.3, 0.4])
    assert evidence["pimple"] == {
        "steps": 80,
        "unconverged_steps": 0,
        "max_outer_correctors": 40,
        "outer_iterations_max": 3,
        "outer_iterations_mean": 3.0,
        "outer_iterations_total": 240,
    }
    assert evidence["max_co"] == 12.5 and evidence["solver_clock_s"] == 10
    assert evidence["step_motion_max_error_m"] == 0 and evidence["stator_motion_max_m"] == 0
    assert result["periodic"]["ok"] and result["periodic"]["quantities"]["mass_flow"]["half_drift"] == pytest.approx(
        0, abs=1e-12
    )
    assert result["window"]["start"] == pytest.approx(0.2) and result["window"]["end"] == pytest.approx(0.4)
    state = load_json(root / "phase-state.json")
    assert state["case_key"] == info["case_key"] and state["initialization"]["kind"] == "cold"
    assert [s["time"] for s in state["states"]] == pytest.approx([0.3, 0.4])


@pytest.mark.parametrize("fault", ["unconverged", "missing", "shortened", "extra_state", "motion", "stator", "drift"])
def test_passing_postflight_refusals(setup, tmp_path, fault):
    sim = setup[0]
    passing(sim)
    root = tmp_path / "case"
    info = prepare(setup, root)
    checked(root)
    passing_solve(root, info)
    log = (root / "log.pimpleFoam").read_text()
    path = root / "postProcessing/sliding/history.csv"
    rows = list(csv.reader(path.open()))
    column = {name: i for i, name in enumerate(rows[0])}
    if fault == "unconverged":
        log = log.replace("PIMPLE: converged in 3 iterations", "PIMPLE: not converged within 40 iterations", 1)
        message = "ended unconverged at max_outer_correctors 40"
    elif fault == "missing":
        log = log.replace("PIMPLE: converged in 3 iterations\n", "", 1)
        message = "one converged outer loop per time step"
    elif fault == "shortened":
        log = log.replace("Courant Number mean", "Time = 0.0025\nCourant Number mean", 1)
        message = "step is fixed"
    elif fault == "extra_state":
        extra = root / "0.20000000000000001"
        shutil.copytree(root / format(0.4, ".17g"), extra)
        mesh = sliding.Mesh.read(root / "constant/polyMesh")
        moved = sliding.rotate_points(
            mesh.points,
            sliding.Rotation(**info["rotation"]),
            0.2 * info["controls"]["omega"],
            mesh.moving_points("rotorCells"),
        )
        write_points(extra / "polyMesh/points", moved)
        message = "cadence"
    elif fault in ("motion", "stator"):
        rows[40][column["motion_error" if fault == "motion" else "stator_motion"]] = "1e-6"
        message = "per-step mesh motion"
    else:
        for row in rows[1:]:
            row[column["torque"]] = str(0.1 * (1 + float(row[0])))
        message = "periodic state: .*extracted_torque half drift"
    (root / "log.pimpleFoam").write_text(log)
    with path.open("w", newline="") as stream:
        csv.writer(stream).writerows(rows)
    with pytest.raises(ValueError, match=message):
        sliding.postflight(root, sim, info)
    if fault == "drift":
        refusal = load_json(root / "transient-refusal.json")
        assert refusal["periodic"]["quantities"]["extracted_torque"]["half_drift"] > 0.01
        assert not (root / "phase-state.json").exists()


def test_pimple_evidence_counts_outer_correctors_per_step():
    c = NS(max_outer_correctors=5)
    log = "Time = 1\nPIMPLE: converged in 2 iterations\nTime = 2\nPIMPLE: converged in 5 iterations\n"
    assert sliding.pimple_evidence(log, [1.0, 2.0], c)["outer_iterations_total"] == 7
    with pytest.raises(ValueError, match="more outer correctors"):
        sliding.pimple_evidence(log.replace("in 5", "in 6"), [1.0, 2.0], c)
    with pytest.raises(ValueError, match="one converged outer loop"):
        sliding.pimple_evidence(log + "PIMPLE: converged in 1 iterations\n", [1.0, 2.0], c)


def test_periodic_state_measures_half_drift_and_trend(setup):
    sim, geom, case, _ = setup
    passing(sim, end_time=0.5, average_periods=3)
    rotation, joint = sliding.resolve_rotation(sim, geom)
    c = sliding.Controls.from_settings(sim.settings, sliding.angular_speed(sim, case, joint))
    raw = history(c)
    raw["torque"] = 0.1 + 0.01 * np.sin(raw["time"] * c.omega * 4)
    reduced = sliding.reduce_history(raw, c, rotation, sliding.physical_inputs(sim, case))
    steady = sliding.periodic_state(reduced, 0.01)
    assert steady["ok"] and abs(steady["quantities"]["extracted_torque"]["half_drift"]) < 1e-9
    raw["torque"] = 0.1 * (1 + 0.1 * (raw["time"] - 0.2) / 0.3)
    drifting = sliding.periodic_state(
        sliding.reduce_history(raw, c, rotation, sliding.physical_inputs(sim, case)), 0.01
    )
    row = drifting["quantities"]["extracted_torque"]
    assert not drifting["ok"] and row["half_drift"] == pytest.approx(0.05 / 1.05, rel=1e-3)
    assert row["trend_across_window"] == pytest.approx(row["half_drift"] * 4 / 3, rel=1e-2)


def test_warm_start_copies_the_steady_mrf_fields_and_shortens_startup(setup, tmp_path):
    sim, _, _, mesh = setup
    velocity, pressure = steady_case(tmp_path / "steady", mesh)
    passing(sim, startup_periods=1, end_time=0.3)
    with pytest.raises(ValueError, match="cold start must exclude"):
        prepare(setup, tmp_path / "cold")
    sim.settings.update(initial_case=str(tmp_path / "steady"), initial_time=100)
    root = tmp_path / "case"
    info = prepare(setup, root)
    warm = info["initialization"]
    assert warm["kind"] == "warm" and warm["source_time_name"] == "100" and warm["fields"] == ["U", "p"]
    assert warm["mrf"]["omega"] == pytest.approx(20 * math.pi) and warm["mesh_identical"]
    assert warm["source_files"]["100/U"] == sliding.sha256_file(tmp_path / "steady/100/U")
    assert set(warm["source_files"]) >= {"constant/MRFProperties", "constant/transportProperties"}
    uniform, copied = sliding.internal_field(root / "0/U")
    assert not uniform and np.array_equal(copied, velocity)
    assert np.array_equal(sliding.internal_field(root / "0/p")[1][:, 0], pressure)
    assert "type totalPressure" in (root / "0/p").read_text() and "MRFProperties" not in str(list(root.rglob("*")))
    assert sliding.Controls(**info["controls"]).average_start == pytest.approx(0.1)
    checked(root)
    passing_solve(root, info)
    assert sliding.postflight(root, sim, info)["initialization"]["source_files"] == warm["source_files"]
    assert load_json(root / "phase-state.json")["initialization"] == info["initialization"]
    other = prepare(setup, tmp_path / "again")
    assert other["case_key"] == info["case_key"]


@pytest.mark.parametrize(
    "fault, message",
    [
        ("mesh", "sliding mesh's own polyMesh files"),
        ("omega", "angular velocity differs"),
        ("axis", "angular velocity differs"),
        ("origin", "not on the joint's axis"),
        ("zone", "one active MRF zone on cell zone rotorCells"),
        ("p0", "operating point"),
        ("nu", "kinematic viscosity"),
        ("turbulence", "turbulence model"),
        ("time", "exactly one steady state"),
        ("cells", "one vector per cell"),
        ("moved", "carries its own mesh"),
        ("restart", "cannot also warm-start"),
    ],
)
def test_warm_start_refusals(setup, tmp_path, fault, message):
    sim, _, _, mesh = setup
    source = tmp_path / "steady"
    kwargs = {
        "omega": {"omega": 30 * math.pi},
        "axis": {"axis": "(0 0 -1)"},
        "origin": {"origin": "(0.02 0.02 0.03)"},
        "p0": {"p0": 150},
    }.get(fault, {})
    steady_case(source, mesh, **kwargs)
    passing(sim, startup_periods=1, end_time=0.3, initial_case=str(source), initial_time=100)
    if fault == "mesh":
        write_points(source / "constant/polyMesh/points", sliding.Mesh.read(mesh).points * 1.001)
    elif fault == "zone":
        text = (source / "constant/MRFProperties").read_text()
        (source / "constant/MRFProperties").write_text(text.replace("cellZone rotorCells", "cellZone other"))
    elif fault == "nu":
        foam(source / "constant/transportProperties", "transportModel Newtonian; nu [0 2 -1 0 0 0 0] 1e-5;")
    elif fault == "turbulence":
        sim.settings["turbulence_model"] = "kOmegaSST"
    elif fault == "time":
        sim.settings["initial_time"] = 50
    elif fault == "cells":
        write_field(source / "100/U", np.zeros((31, 3)), binary=True)
    elif fault == "moved":
        write_points(source / "100/polyMesh/points", sliding.Mesh.read(mesh).points)
    elif fault == "restart":
        sim.settings.update(restart_case=str(tmp_path / "x"), restart_time=0.1)
    with pytest.raises(ValueError, match=message):
        sliding.validate_settings(sim)
        prepare(setup, tmp_path / "case")


def test_internal_field_reads_ascii_binary_uniform_and_refuses_foreign_binary(tmp_path):
    vectors = np.array([[1.5, -2, 3e-7], [4, 5, 6], [7, 8, 9.25]])
    for binary in (True, False):
        write_field(tmp_path / "U", vectors, binary=binary)
        uniform, values = sliding.internal_field(tmp_path / "U")
        assert not uniform and np.array_equal(values, vectors)
        write_field(tmp_path / "p", vectors[:, 0], binary=binary)
        assert np.array_equal(sliding.internal_field(tmp_path / "p")[1][:, 0], vectors[:, 0])
    (tmp_path / "inline").write_text(
        "FoamFile { format ascii; class volVectorField; }\ninternalField nonuniform List<vector> 2((1 2 3)(4 5 6));\n"
    )
    assert sliding.internal_field(tmp_path / "inline")[1].tolist() == [[1, 2, 3], [4, 5, 6]]
    (tmp_path / "uniform").write_text("FoamFile { format ascii; }\ninternalField uniform (0 0 2.5);\n")
    uniform, values = sliding.internal_field(tmp_path / "uniform")
    assert uniform and values.tolist() == [[0, 0, 2.5]]
    assert sliding.internal_entry(uniform, values) == "uniform (0 0 2.5)"
    assert sliding.internal_entry(True, np.array([[3.0]])) == "uniform 3"
    write_field(tmp_path / "U", vectors, binary=True)
    data = (tmp_path / "U").read_bytes()
    for bad in (data.replace(b"scalar=64", b"scalar=32"), data.replace(b"LSB", b"MSB"), data[:200]):
        (tmp_path / "bad").write_bytes(bad)
        with pytest.raises(ValueError):
            sliding.internal_field(tmp_path / "bad")


@pytest.mark.parametrize("invalid", [0, -1, 2.5, "2.5", "unknown"])
def test_local_solver_process_count_must_be_a_positive_integer(setup, tmp_path, monkeypatch, invalid):
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    setup[0].settings["processes"] = invalid
    with pytest.raises(ValueError, match="processes"):
        prepare(setup, tmp_path / "local")


@pytest.mark.parametrize("route", ["settings", "environment"])
def test_cloud_solver_process_count_uses_the_entire_node(setup, tmp_path, monkeypatch, route):
    spec = "azure:eastus:Standard_HB368rs_v5"
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    sim = setup[0]
    sim.settings["processes"] = 3
    if route == "settings":
        sim.settings["remote"] = spec
    else:
        monkeypatch.setenv("OPENCAD_REMOTE", spec)
    case = tmp_path / "remote"
    assert prepare(setup, case)["processes"] == 368
    assert "numberOfSubdomains 368;" in (case / "system/decomposeParDict").read_text()


def test_parallel_case_scripts_and_exact_restart_time(setup, tmp_path):
    sim = setup[0]
    passing(sim, processes=4)
    info = prepare(setup, tmp_path / "case")
    assert info["processes"] == 4 and info["cells"] == 32
    assert "numberOfSubdomains 4; method scotch;" in (tmp_path / "case/system/decomposeParDict").read_text()
    pre, solve = sliding.pre_script(4), sliding.solve_script(4)
    assert "decomposePar -force" in pre and "points0" in pre
    assert "mpirun --oversubscribe -np 4 pimpleFoam -parallel > log.pimpleFoam" in solve
    assert "reconstructPar -newTimes" in solve and solve.index("pimpleFoam") < solve.index("reconstructPar")
    assert "decomposePar" not in sliding.pre_script(1) and "mpirun" not in sliding.solve_script(1)
    assert "reconstructPar" not in sliding.solve_script(1)
    assert sliding.container_memory({}, 1_580_000) == "13G" and sliding.container_memory({}, 32) == "4G"
    assert sliding.container_memory({"memory": "32G"}, 32) == "32G"
    sim.settings.pop("processes")
    serial = prepare(setup, tmp_path / "serial")
    checked(tmp_path / "serial")
    passing_solve(tmp_path / "serial", serial)
    sliding.postflight(tmp_path / "serial", sim, serial)
    sim.settings.update(restart_case=str(tmp_path / "serial"), restart_time=0.4, end_time=0.7, processes=4)
    resumed = prepare(setup, tmp_path / "resume")
    assert resumed["restart"]["time"] == pytest.approx(0.4)
    assert resumed["processes"] == 4
    time_name = resumed["restart"]["time_name"]
    assert f"-time {time_name} -noFunctionObjects" in sliding.pre_script(4, time_name)
    assert (tmp_path / "resume" / time_name / "phi").is_file()
    sim.settings["processes"] = 1
    assert prepare(setup, tmp_path / "serial-resume")["restart"]["time"] == pytest.approx(0.4)


def decompose(root, shares):
    """decomposePar's processor meshes for parallel_preflight: each share's points and pointProcAddressing."""
    original = sliding.points(root / "constant/polyMesh/points0")
    for i, share in enumerate(shares):
        mesh = root / f"processor{i}/constant/polyMesh"
        mesh.mkdir(parents=True)
        write_points(mesh / "points", original[share])
        foam(mesh / "pointProcAddressing", f"{len(share)}\n(\n" + "\n".join(map(str, share)) + "\n)", "labelList")


def test_parallel_preflight_gives_each_processor_its_original_points0(setup, tmp_path):
    import subprocess

    passing(setup[0], processes=2)
    root = tmp_path / "case"
    prepare(setup, root)
    n = len(sliding.points(root / "constant/polyMesh/points0"))
    decompose(root, [list(range(n // 2 + 4)), list(range(n // 2 - 4, n))])
    loop = sliding.pre_script(2).split("\n", 2)[2]
    subprocess.run(["bash", "-c", loop], cwd=root, check=True)
    assert "object points0;" in (root / "processor0/constant/polyMesh/points0").read_text()
    record = sliding.parallel_preflight(root, 2)
    assert record["method"] == "scotch" and set(record["points0"]) == {
        "processor0/constant/polyMesh/points0",
        "processor1/constant/polyMesh/points0",
    }
    with pytest.raises(ValueError, match="exactly 3 processor"):
        sliding.parallel_preflight(root, 3)
    points0 = root / "processor1/constant/polyMesh/points0"
    shifted = sliding.points(points0)
    write_points(points0, np.roll(shifted, 1, axis=0))
    with pytest.raises(ValueError, match="processor1 points0 is not its share"):
        sliding.parallel_preflight(root, 2)
    shutil.rmtree(root / "processor1")
    shutil.rmtree(root / "processor0")
    decompose(root, [list(range(n // 2)), list(range(n // 2, n - 1))])
    subprocess.run(["bash", "-c", loop], cwd=root, check=True)
    with pytest.raises(ValueError, match="do not cover"):
        sliding.parallel_preflight(root, 2)


def test_parallel_restart_preflight_checks_each_moved_point_and_state_file(setup, tmp_path):
    root = tmp_path / "case"
    setup[0].settings["processes"] = 2
    prepare(setup, root)
    original = sliding.points(root / "constant/polyMesh/points0")
    moved = original + [0.01, 0, 0]
    selected = "0.037"
    state = root / selected
    write_points(state / "polyMesh/points", moved)
    (state / "U_0").write_text("old velocity")
    (state / "uniform").mkdir()
    (state / "uniform/time").write_text("selected time")
    shares = np.array_split(np.arange(len(original)), 2)
    decompose(root, shares)
    for i, indices in enumerate(shares):
        rank = root / f"processor{i}"
        shutil.copyfile(rank / "constant/polyMesh/points", rank / "constant/polyMesh/points0")
        shutil.copytree(state, rank / selected)
        write_points(rank / selected / "polyMesh/points", moved[indices])
    record = sliding.parallel_preflight(root, 2, selected)
    assert record["restart_time"] == selected and record["restart_fields"] == ["U_0", "uniform/time"]
    rank = root / "processor1" / selected
    (rank / "U_0").unlink()
    with pytest.raises(ValueError, match="processor1 is missing.*U_0"):
        sliding.parallel_preflight(root, 2, selected)
    shutil.copyfile(state / "U_0", rank / "U_0")
    write_points(rank / "polyMesh/points", original[shares[1]])
    with pytest.raises(ValueError, match="processor1 moved mesh differs"):
        sliding.parallel_preflight(root, 2, selected)


def test_parallel_run_decomposes_then_solves_with_checked_points0(setup, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(sliding.runtime, "detect", lambda: "fake")
    monkeypatch.setattr(sliding.runtime, "has_image", lambda *args: True)

    def execute(root, script, name, **kwargs):
        calls.append((name, kwargs))
        if name == "Allpre":
            checked(root)
            n = len(sliding.points(root / "constant/polyMesh/points0"))
            decompose(root, [list(range(n // 2)), list(range(n // 2, n))])
            for i in range(2):
                mesh = root / f"processor{i}/constant/polyMesh"
                shutil.copyfile(mesh / "points", mesh / "points0")
        else:
            passing_solve(root, load_json(root / "sliding-case.json"))
        return {"code": 0, "runtime": "synthetic-test"}

    monkeypatch.setattr(sliding, "execute", execute)
    sim, geom, case, _ = setup
    passing(sim, processes=2, memory="6G")
    obs = [NS(id="mass", quantity="mass_flow", unit="kg/s", case="run")]
    result = sliding.run(sim, obs, geom, {"run": case})
    assert result["status"] == "ok", result
    assert [name for name, _ in calls] == ["Allpre", "Allsolve"]
    assert calls[1][1] == {"timeout": 3600, "processes": 2, "memory": "6G", "remote_spec": ""}
    run = result["runs"][0]
    assert run["processes"] == 2 and run["execution"]["processes"] == 2
    assert "2 process(es)" in " ".join(result["assumptions"])
    directory = Path(run["directory"])
    assert load_json(directory / "phase-state.json")["decomposition"]["method"] == "scotch"


def test_remote_execution_sends_one_job_per_script(setup, tmp_path, monkeypatch):
    from opencad.sim import remote

    jobs = []
    monkeypatch.setattr(
        remote, "run_many", lambda batch, spec: jobs.extend((job, spec) for job in batch) or [{"code": 0}]
    )
    monkeypatch.setattr(
        sliding.runtime, "run", lambda *args, **kwargs: pytest.fail("remote run reached the local runtime")
    )
    root = tmp_path / "case"
    root.mkdir()
    result = sliding.execute(root, "true\n", "Allsolve", timeout=60, processes=368, memory="24G", remote_spec="azure:x")
    job, spec = jobs[0]
    assert result == {"code": 0} and spec == "azure:x" and job["cpus"] == 368 and job["memory"] == "24G"
    assert job["upload_processors"]
    assert job["argv"] == ["bash", "/case/Allsolve"] and job["case_dir"] == root and job["pull"] == ["*"]
    assert job["watchdog"]["no_progress_s"] == 60
    assert "OMPI_ALLOW_RUN_AS_ROOT=1" in (root / "Allsolve").read_text()
    monkeypatch.setattr(sliding.runtime, "detect", lambda: pytest.fail("a remote run needs no local runtime"))
    monkeypatch.setattr(sliding, "execute", lambda *args, **kwargs: {"code": 1})
    setup[0].settings["remote"] = "azure:x"
    result = sliding.run(setup[0], [], setup[1], {"run": setup[2]})
    assert result["status"] == "failed" and "preflight command failed" in result["error"]


def test_temporal_ladder_under_the_passing_policy_coarsens_steps_per_passing(setup):
    sim, geom, case, _ = setup
    passing(sim, time_steps=[0.0125, 0.00625, 0.005], period_counts=[2])
    _, joint = sliding.resolve_rotation(sim, geom)
    base = sliding.Controls.from_settings(sim.settings, sliding.angular_speed(sim, case, joint))
    with pytest.raises(ValueError, match="min_samples_per_bin"):
        sliding.temporal_controls(base, sim.settings)
    sim.settings["time_steps"] = [0.00625, 0.005]
    ladder = sliding.temporal_controls(base, sim.settings)
    assert [c.steps_per_passing for c in ladder] == [4, 5]
    sim.settings["time_steps"] = [0.006, 0.005]
    with pytest.raises(ValueError, match="blade passing"):
        sliding.temporal_controls(base, sim.settings)
