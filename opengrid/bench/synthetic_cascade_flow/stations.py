"""Read signed inlet/outlet stations from an ASCII OpenFOAM simpleFoam return."""
import argparse
import json
import math
import re
from pathlib import Path

import numpy as np


def block(text, key):
    match = re.search(r"(?m)^\s*" + re.escape(key) + r"\s*\{([^{}]*)\}", text)
    if match is None:
        raise ValueError(f"missing block {key}")
    return match[1]


def values(text, keyword, n, components):
    match = re.search(r"\b" + keyword + r"\s+uniform\s+([^;]+);", text)
    if match:
        value = np.fromstring(match[1].strip(" ()"), sep=" ")
        if len(value) != components:
            raise ValueError(f"wrong width for uniform {keyword}")
        return np.tile(value, (n, 1))
    kind = "scalar" if components == 1 else "vector"
    match = re.search(r"\b" + keyword + r"\s+nonuniform\s+List<" + kind +
                      r">\s+(\d+)\s*\((.*?)\)\s*;", text, re.S)
    if not match or int(match[1]) != n:
        raise ValueError(f"wrong or missing {keyword} list length {n}")
    return np.fromstring(match[2].replace("(", " ").replace(")", " "), sep=" ").reshape(n, components)


def station(phi, velocity, pressure):
    flux = math.fsum(phi)
    if not flux or not np.isfinite(flux) or not np.isfinite(velocity).all() or not np.isfinite(pressure).all():
        raise ValueError("station flux/pressure/velocity is invalid")
    def mean(x):
        return math.fsum(phi * x) / flux
    ux, uy = mean(velocity[:, 0]), mean(velocity[:, 1])
    return {"faces": len(phi), "outward_volume_flux_m3_s": flux,
            "reverse_faces": int((phi * flux < 0).sum()), "velocity_xy_m_s": [ux, uy],
            "angle_deg": math.degrees(math.atan2(uy, ux)),
            "total_kinematic_pressure_m2_s2": mean(pressure + (velocity * velocity).sum(axis=1) / 2)}


def controls():
    flow = np.array([-2., -1.])
    u = np.array([[.8, -.6, 0.], [.8, -.6, 0.]])
    for gauge in (0., 100.):
        a, b = [station(f, u, np.full(2, gauge)) for f in (flow, -flow)]
        assert a["angle_deg"] == b["angle_deg"] and abs(a["angle_deg"] + 36.86989764584402) < 1e-12
        assert a["total_kinematic_pressure_m2_s2"] == b["total_kinematic_pressure_m2_s2"] == gauge + .5
    r = station(np.array([3., -1.]), np.array([[2., 0., 0.], [1., 2., 0.]]), np.array([0., 1.]))
    assert r["reverse_faces"] == 1 and r["velocity_xy_m_s"] == [2.5, -1.]
    assert r["total_kinematic_pressure_m2_s2"] == (3 * 2 - 3.5) / 2
    return {"uniform_turning_loss": True, "pressure_gauge": True, "signed_backflow": True}


def read(path):
    case = path / "case"
    mesh = case / "constant/polyMesh"
    log = (case / "log.simpleFoam").read_text()
    iterations = [int(i) for i in re.findall(r"^Time = (\d+)$", log, re.M)]
    if not iterations:
        raise ValueError("no native updates")
    step = iterations[-1]
    solution = case / str(step)
    boundary = (mesh / "boundary").read_text()
    owner_text = (mesh / "owner").read_text()
    owners = re.search(r"\n(\d+)\s*\(([^()]*)\)", owner_text, re.S)
    owner = np.fromstring(owners[2], sep=" ", dtype=np.int64)
    if len(owner) != int(owners[1]):
        raise ValueError("unexpected native owner list")
    fields = {name: (solution / name).read_text() for name in ("phi", "U", "p")}
    cells = json.loads((path / "inputs.json").read_text())["cells"]
    p = values(fields["p"], "internalField", cells, 1).ravel()
    result = {"iterations": step, "stations": {}, "controls": controls()}
    for name in ("inlet", "outlet"):
        extent = block(boundary, name)
        n = int(re.search(r"nFaces\s+(\d+)", extent)[1])
        start = int(re.search(r"startFace\s+(\d+)", extent)[1])
        phi = values(block(fields["phi"], name), "value", n, 1).ravel()
        u = values(block(fields["U"], name), "value", n, 3)
        patch_p = block(fields["p"], name)
        if name == "inlet":
            if not re.search(r"type\s+zeroGradient;", patch_p):
                raise ValueError("inlet pressure boundary differs")
            pressure = p[owner[start:start+n]]
        else:
            if not re.search(r"type\s+fixedValue;", patch_p):
                raise ValueError("outlet pressure boundary differs")
            pressure = values(patch_p, "value", n, 1).ravel()
        s = station(phi, u, pressure)
        rows = np.loadtxt(case / f"postProcessing/{name}Flux/0/surfaceFieldValue.dat", ndmin=2)
        if rows[-1, 0] != step:
            raise ValueError("native monitor and final field have different iterations")
        native = rows[-1, 1]
        s["native_outward_flux_m3_s"] = float(native)
        if not math.isclose(s["outward_volume_flux_m3_s"], native, rel_tol=1e-11):
            raise ValueError("native/field station flux sums differ")
        result["stations"][name] = s
    a, b = result["stations"].values()
    qi, qo = a["outward_volume_flux_m3_s"], b["outward_volume_flux_m3_s"]
    if not qi < 0 < qo:
        raise ValueError("wrong native inlet/outlet flux sign")
    imbalance = abs(qi + qo) / abs(qi)
    drop = a["total_kinematic_pressure_m2_s2"] - b["total_kinematic_pressure_m2_s2"]
    simple = re.search(r"SIMPLE solution converged in (\d+) iterations", log)
    mesh_ok = re.search(r"^Mesh OK\.$", (case / "log.checkMesh").read_text(), re.M) is not None
    result.update(mass_imbalance=imbalance, turning_deg=b["angle_deg"] - a["angle_deg"],
                  kinematic_total_pressure_drop_m2_s2=drop, loss_coefficient=drop / .5,
                  native_mesh_ok=mesh_ok, native_converged=bool(simple),
                  native_convergence_iterations=int(simple[1]) if simple else None,
                  preflight_passed=bool(simple and mesh_ok and imbalance <= 1e-6))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path)
    parser.add_argument("--controls", action="store_true")
    args = parser.parse_args()
    result = controls() if args.controls else read(args.directory)
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result.get("preflight_passed", True) else 1)
