"""Recompute the first Stage 35 fine-tip mass residual on its original twenty-point stencil."""
import argparse
import csv
import json
import math
from pathlib import Path
import sys
from zipfile import BadZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from first_update import CV, checked, replay as measured_updates, update

STENCIL_SHA = "385002284e8e41fe79edb700819893b2c199f1d71ff3ba86c457081edde4b024"


def dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b, strict=True))


def gas(conserved, turbulent_energy):
    rho, *momentum, energy = conserved
    if rho <= 0:
        raise ValueError("Nonpositive gas density")
    velocity = [m / rho for m in momentum]
    thermal = energy / rho - dot(velocity, velocity) / 2 - turbulent_energy
    if thermal <= 0:
        raise ValueError("The gas state requires positive density and internal energy")
    return (velocity, energy / rho + 0.4 * thermal, thermal / CV)


def outward_mass(left, right, normals, grid):
    """First-order Roe mass flux, including the moving grid and the deck's entropy fix."""
    ul, vl, hl = left
    ur, vr, hr = right
    area = math.sqrt(dot(normals, normals))
    unit = [n / area for n in normals]
    weight = math.sqrt(ur[0] / ul[0])
    velocity = [(l + weight * r) / (1 + weight) for l, r in zip(vl, vr, strict=True)]
    enthalpy = (hl + weight * hr) / (1 + weight)
    v_squared = dot(velocity, velocity)
    sound = math.sqrt(0.4 * (enthalpy - v_squared / 2))
    grid_speed = dot(grid, unit)
    speed = dot(velocity, unit) - grid_speed
    floor = 0.2 * (abs(speed) + sound)
    contact, plus, minus = (max(abs(s), floor) for s in (speed, speed + sound, speed - sound))

    drho, *dm, denergy = [r - l for l, r in zip(ul, ur, strict=True)]
    dp = 0.4 * (denergy - dot(velocity, dm) + v_squared * drho / 2)
    normal_jump = dot([m - v * drho for m, v in zip(dm, velocity, strict=True)], unit)
    forward = (dp + sound * normal_jump) / (2 * sound**2)
    backward = (dp - sound * normal_jump) / (2 * sound**2)
    dissipation = contact * drho + (plus - contact) * forward + (minus - contact) * backward
    centered = dot(ul[1:4], unit) + dot(ur[1:4], unit) - grid_speed * (ul[0] + ur[0])
    return area * (centered - dissipation) / 2


def agree(actual, reference, quantity):
    if not math.isclose(actual, reference, rel_tol=5e-9, abs_tol=1e-21):
        raise ValueError(f"{quantity} differs from the archived residual")


def measure(fixture, cap, reference_key=None):
    states = {}
    temperatures = {}
    for point, site in fixture["sites"].items():
        u = site["working"] if cap is None else update(site, cap)[1]
        v, h, temperatures[point] = gas(u, site["entering_sst_k"])
        states[point] = (u, v, h)
    results = {}
    for name, probe in fixture["probes"].items():
        point = probe["point"]
        reference = probe["reference"].get(reference_key)
        inflows = []
        for neighbor, normal in probe["outward_normals_m2"].items():
            grid = [(l + r) / 2 for l, r in zip(fixture["sites"][point]["grid_velocity"],
                                                 fixture["sites"][neighbor]["grid_velocity"], strict=True)]
            inward = -outward_mass(states[point], states[neighbor], normal, grid)
            if reference:
                agree(inward, reference["face_inflow_kg_s"][neighbor], f"{name} face {neighbor}")
            inflows.append(inward)
        # SU2 adds the geometric conservation term to its outward spatial residual.
        net = math.fsum([*inflows, -states[point][0][0] * probe["grid_volume_rate_m3_s"]])
        if reference:
            agree(net, reference["total_inflow_kg_s"], name)
        if cap is None:
            agree(net, probe["native_entering_rhs_kg_s"], f"{name} entering native right-hand side")
        results[name] = {"signed_inflow_kg_s": net, "temperature_K": temperatures[point]}
        if reference:
            results[name]["archived_sst_error_bound_kg_s"] = reference["sst_error_bound_kg_s"]
    return results


def replay(cap=None):
    fixture = json.loads(checked((HERE / "gas-stencil.json").read_bytes(), STENCIL_SHA))
    native = measured_updates()
    if native["native_return_sha256"] != fixture["native_return_sha256"]:
        raise ValueError("The stencil and the four observed updates belong to different returns")
    cases = {"U201": measure(fixture, None, "U201")}
    for index, fraction in enumerate((0.20, 0.10)):
        result = measure(fixture, fraction, str(fraction))
        for name, row in result.items():
            actual = native["sites"][name]["observations"][index]["independent_measured_K"]
            if abs(row["temperature_K"] - actual) > 5e-6:
                raise ValueError(f"{name} differs from its independently observed temperature")
        cases[str(fraction)] = result
    output = {"cases": cases, "original_points": len(fixture["sites"]), "instrumented_exit": native["instrumented_exit"],
              "new_solver_updates": 0, "post_update_sst": "entering value held fixed"}
    if cap is not None:
        output["frozen_estimate"] = {"cap": cap, "sites": measure(fixture, cap)}
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cap", type=float, help="Also evaluate a different cap along the same solved gas directions.")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = replay(args.cap)
    except (OSError, ValueError, BadZipFile, KeyError, StopIteration, csv.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0
    cases = result["cases"]
    print("Net mass inflow at the four blade points (10^-12 kg/s). Positive means inward.")
    print("Point        entering    after 20%    after 10%" + ("     estimate" if args.cap is not None else ""))
    for name in cases["U201"]:
        values = [case[name]["signed_inflow_kg_s"] for case in cases.values()]
        if args.cap is not None:
            values.append(result["frozen_estimate"]["sites"][name]["signed_inflow_kg_s"])
        print(f"{name:8}" + "".join(f"{value * 1e12:13.5f}" for value in values))
    print("Entering values reproduce the native equations. Later values use the original gas directions and entering SST k.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
