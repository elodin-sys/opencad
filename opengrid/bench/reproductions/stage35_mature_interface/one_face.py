"""Replay the recorded SU2 Roe and SST one-face fluxes. Uses the Python standard library."""

import csv
import hashlib
import io
import json
import math
from pathlib import Path


FIXTURE = Path(__file__).resolve().parent / "one-face"
PROVENANCE = "0fb6bdc6ebd1b4f64c76cbbb4103789a1e7c06bc1415922b77c27917eeeb0fd7"
GAMMA = 1.4


def checked(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch for {path.name}")
    return data


def state(rho, p, u, k, grid, normal):
    enthalpy = GAMMA / (GAMMA - 1) * p / rho + 0.5 * u * u + k
    conserved = (rho, rho * u, rho * enthalpy - p)
    flux = (rho * u, rho * u * u + p, rho * u * enthalpy)
    return enthalpy, conserved, [normal * (f - grid * q) for f, q in zip(flux, conserved)]


def roe(left, right, grid, normal):
    h_l, conserved_l, flux_l = state(*left, grid, normal)
    h_r, conserved_r, flux_r = state(*right, grid, normal)
    ratio = math.sqrt(right[0] / left[0])
    u = (left[2] + ratio * right[2]) / (1 + ratio)
    h = (h_l + ratio * h_r) / (1 + ratio)
    a = math.sqrt((GAMMA - 1) * (h - 0.5 * u * u))
    drho, dm, de = (r - l for l, r in zip(conserved_l, conserved_r))
    # Decompose the conserved jump into left acoustic, contact, and right acoustic waves.
    acoustic = (GAMMA - 1) * (de - u * dm + 0.5 * u * u * drho) / (a * a)
    difference = (dm - u * drho) / a
    strengths = (0.5 * (acoustic - difference), drho - acoustic, 0.5 * (acoustic + difference))
    vectors = ((1, u-a, h-u*a), (1, u, 0.5*u*u), (1, u+a, h+u*a))
    floor = 0.2 * (abs(u - grid) + a)
    weights = [strength * max(abs(v - grid), floor) for strength, v in zip(strengths, (u-a, u, u+a))]
    return [
        0.5 * (flux_l[n] + flux_r[n] - sum(w * vec[n] for w, vec in zip(weights, vectors)))
        for n in range(3)
    ]


def replay(directory=FIXTURE):
    provenance = json.loads(checked(directory / "provenance.json", PROVENANCE))
    raw = checked(directory / "flux.csv", provenance["native_csv_sha256"])
    results = {}
    for row in csv.DictReader(io.StringIO(raw.decode("ascii"))):
        name = row.pop("case")
        values = {key: float(v) for key, v in row.items()}
        left, right = (tuple(values[f"{k}_{side}"] for k in ("rho", "p", "u", "k")) for side in ("i", "j"))
        grid, normal = values["grid"], values["normal"]
        total = roe(left, right, grid, normal)
        gas = roe((*left[:3], 0), (*right[:3], 0), grid, normal)
        speed = normal * (0.5 * (left[2] + right[2]) - grid)
        k_flux = max(speed, 0) * left[0] * left[3] + min(speed, 0) * right[0] * right[3]
        split = (gas[0], gas[1], gas[2] + k_flux)
        for prefix, reference in (("stock", total), ("gas", gas), ("split", split)):
            for column, expected in zip(("mass", "mom", "E"), reference):
                if not math.isclose(values[f"{prefix}_{column}"], expected, rel_tol=1e-13, abs_tol=5e-8):
                    raise ValueError(f"{name}: {prefix}_{column} disagrees with the independent Roe calculation")
        if not all(math.isclose(values[key], k_flux, rel_tol=1e-13, abs_tol=2e-11) for key in ("native_sst", "helper_k")):
            raise ValueError(f"{name}: signed turbulence-energy transport disagrees")
        results[name] = values
    stationary = results["stationary"]
    jump = results["gas_jump_constant_k"]
    return {
        "native_face_cases_verified": len(results),
        "stationary_full_enthalpy_Roe": {"kg_s": stationary["stock_mass"], "W": stationary["stock_E"]},
        "stationary_split": {"kg_s": stationary["split_mass"], "W": stationary["split_E"]},
        "turbulence_energy_W": {key: results[key]["native_sst"] for key in ("forward", "reverse")},
        "gas_jump_constant_k": {
            "native_scalar_W": jump["native_sst"],
            "gas_mass_times_k_W": jump["gas_mass"] * jump["k_i"],
            "signed_difference_W": jump["native_sst"] - jump["gas_mass"] * jump["k_i"],
        },
    }


if __name__ == "__main__":
    try:
        result = replay()
    except (OSError, ValueError) as error:
        print(json.dumps({"status": "unavailable", "reason": str(error)}))
        raise SystemExit(2)
    print(json.dumps(result, indent=2, allow_nan=False))
