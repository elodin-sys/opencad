"""Bound the heat available in the observed wall and its first fluid neighbor."""
import json
import math
from pathlib import Path
import runpy
import sys


HERE = Path(__file__).resolve().parent
NATIVE = runpy.run_path(str(HERE / "check.py"))
CV = 287.058 / 0.4  # J/(kg K), from the issued ideal-gas deck


def available(fluid, wall):
    cells = (fluid, wall)
    mass = [cell["volume"] * cell["density"] for cell in cells]
    if not all(math.isfinite(m) and m > 0 for m in mass):
        raise ValueError("Both control volumes must contain positive finite mass")
    total_mass = sum(mass)
    velocity = [tuple(cell["velocity_" + axis] for axis in "xyz") for cell in cells]
    total_energy = math.fsum(m * (cell["enthalpy"] - cell["pressure"] / cell["density"])
                             for m, cell in zip(mass, cells))
    momentum = [math.fsum(m * u[i] for m, u in zip(mass, velocity)) for i in range(3)]
    minimum_motion = math.fsum(p*p for p in momentum) / (2 * total_mass)
    # At fixed total momentum, energy in the common velocity cannot become heat.
    upper = (total_energy - minimum_motion) / (CV * total_mass)
    heat_only = math.fsum(m * c["temperature"] for m, c in zip(mass, cells)) / total_mass
    turbulence = math.fsum(m * c["k"] for m, c in zip(mass, cells))
    relative_motion = mass[0] * mass[1] / (2 * total_mass) * math.fsum(
        (a-b)**2 for a, b in zip(*velocity))
    independent = heat_only + (turbulence + relative_motion) / (CV * total_mass)
    if not math.isclose(upper, independent, rel_tol=0, abs_tol=1e-8):
        raise ValueError("Conserved-energy and temperature-based calculations disagree")
    return {"heat_exchange_only_K": heat_only, "upper_bound_K": upper,
            "upper_bound_permits_100_K": upper >= 100,
            "wall_fraction_of_pair_mass": mass[1] / total_mass}


def replay():
    raw = (HERE / "original.json").read_bytes()
    original = NATIVE["checked"](raw)
    rows = []
    for case in json.loads(raw)["cases"]:
        _, name, _, _, left, right, _ = case["kernel_input"].split()
        fields = NATIVE["FIELDS"]
        fluid, wall = (dict(zip(fields, NATIVE["doubles"](block, len(fields))))
                       for block in (left, right))
        rows.append({"edge": name, **available(fluid, wall)})
    return {"original_log_sha256": original["source_log_sha256"], "rows": rows}


if __name__ == "__main__":
    try:
        result = replay()
    except (KeyError, ValueError, OSError) as error:
        print(error, file=sys.stderr)
        sys.exit(2)
    print(json.dumps(result, indent=2, allow_nan=False))
    sys.exit(0 if all(row["upper_bound_permits_100_K"] for row in result["rows"]) else 1)
