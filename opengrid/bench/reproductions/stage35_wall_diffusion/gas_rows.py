"""Replay the two measured wall rows at the fifth fine-grid Stage 35 update."""
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


SOURCE = Path(__file__).with_name("fifth-update.rows")
ROW_SHA256 = "cf513b2e0a9bbc75a0efd8d2829c627ff124ec091e58bbb43b664aa0ef6fc7a2"
CV = Fraction(287.058 / 0.4)  # Original ideal-gas deck, J/(kg K).
SST_K = Fraction(1e-10)  # Both sites, original scientific return, J/kg.
SITES = (8898380, 6660469)  # Cold blade point and its warm blade control.


def read_rows(raw):
    if sha256(raw).hexdigest() != ROW_SHA256:
        raise ValueError("Fifth-update records do not match the native return")
    rows = {}
    for line in raw.decode("ascii").splitlines():
        tag, phase, kind, step, rank, site, column, equation, *values = line.split()
        if (tag, step, rank) != ("GAS_ROW1", "4", "350"):
            raise ValueError("Unexpected record owner or update")
        key = (int(site), phase, kind, int(column), int(equation))
        rows[key] = [Fraction(float.fromhex(v)) for v in values]
    return rows


def dot(left, right):
    return sum(a * b for a, b in zip(left, right, strict=True))


def solve(matrix, rhs):
    """Solve the small frozen linear system without rounding its signed coefficients."""
    size = len(rhs)
    augmented = [list(row) + [b] for row, b in zip(matrix, rhs, strict=True)]
    for j in range(size):
        pivot = next((i for i in range(j, size) if augmented[i][j]), None)
        if pivot is None:
            raise ValueError("Singular local wall system")
        augmented[j], augmented[pivot] = augmented[pivot], augmented[j]
        row = augmented[j]
        augmented[j] = [v / row[j] for v in row]
        for i in range(size):
            if i != j:
                factor = augmented[i][j]
                augmented[i] = [a - factor * b for a, b in zip(augmented[i], augmented[j])]
    solution = [row[-1] for row in augmented]
    if any(dot(row, solution) != b for row, b in zip(matrix, rhs, strict=True)):
        raise ValueError("Local mass, energy or momentum equation did not close")
    return solution


def corrected_states(rows, impose_wall_speed):
    # Five unknowns per site: mass, three momentum components, and energy per volume.
    index = {site: 5 * i for i, site in enumerate(SITES)}
    matrix, rhs = [], []
    for site in SITES:
        start = index[site]
        old = rows[site, "I", "old", site, -1]
        alpha, = rows[site, "A", "relax", site, -1]
        velocity = rows[site, "I", "cell", site, -1][3:]
        for which, equation in enumerate((0, 4)):
            row = [Fraction(0)] * 10
            target = rows[site, "P", "rhs", site, -1][which]
            for (owner, phase, kind, column, eq), coefficients in rows.items():
                if (owner, phase, kind, eq) != (site, "P", "coef", equation):
                    continue
                if column in index:
                    offset = index[column]
                    row[offset:offset + 5] = coefficients
                else:
                    target -= dot(coefficients, rows[column, "S", "owner_x", column, -1])
            matrix.append(row)
            rhs.append(target)

        for component, speed in enumerate(velocity, 1):
            row = [Fraction(0)] * 10
            if impose_wall_speed:
                # old_m + alpha*dm = (old_rho + alpha*drho)*wall_speed.
                row[start + component] = alpha
                row[start] = -alpha * speed
                target = old[0] * speed - old[component]
            else:
                row[start + component] = Fraction(1)
                target = rows[site, "S", "owner_x", site, -1][component]
            matrix.append(row)
            rhs.append(target)

    answer = solve(matrix, rhs)
    states = {}
    for site, start in index.items():
        old = rows[site, "I", "old", site, -1]
        alpha, = rows[site, "A", "relax", site, -1]
        states[site] = [v + alpha * dv for v, dv in zip(old, answer[start:start + 5], strict=True)]
    return states


def wall_temperature(state, velocity):
    if state[0] <= 0:
        raise ValueError("Nonpositive gas density")
    return float((state[4] / state[0] - dot(velocity, velocity) / 2 - SST_K) / CV)


def replay(raw):
    rows = read_rows(raw)
    cases = {
        "native": {g: rows[g, "A", "u", g, -1] for g in SITES},
        "exact_mass_energy": corrected_states(rows, impose_wall_speed=False),
        "exact_mass_energy_at_wall_speed": corrected_states(rows, impose_wall_speed=True),
    }
    return {name: {site: wall_temperature(state, rows[site, "I", "cell", site, -1][3:])
                   for site, state in states.items()} for name, states in cases.items()}


if __name__ == "__main__":
    try:
        temperatures = replay(SOURCE.read_bytes())
    except (OSError, KeyError, ValueError, ArithmeticError) as error:
        print(error, file=sys.stderr)
        sys.exit(2)
    print(json.dumps({"wall_temperature_K": temperatures, "minimum_K": 100}, indent=2, allow_nan=False))
    sys.exit(0 if all(min(pair.values()) >= 100 for pair in temperatures.values()) else 1)
