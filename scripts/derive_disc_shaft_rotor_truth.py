"""Analytic references for truth/cases/disc-shaft-rotor: a steel annular disc spun with a free bore (plane stress), the
clamped-clamped shaft's bending modes (Euler-Bernoulli), and the simply supported shaft carrying the disc at midspan as a
point mass (exact symmetric-mode frequency equation). Writes truth/cases/disc-shaft-rotor/truth/disc-shaft-rotor-truth.yaml.

Sources: Timoshenko and Goodier, Theory of Elasticity, 3rd ed., section 32 (rotating disc); Blevins, Formulas for Natural
Frequency and Mode Shape, table 8-1 (clamped-clamped beam roots)."""

from __future__ import annotations

import math
from pathlib import Path

import yaml
from scipy import optimize

E, NU, RHO = 200e9, 0.3, 7800.0
SHAFT_D, SHAFT_L = 0.020, 0.800
DISC_A, DISC_B, DISC_T = 0.010, 0.140, 0.010
SPIN_RPM = 10000.0
CC_ROOTS = (4.730040745, 7.853204624)  # clamped-clamped beta*L, Blevins table 8-1

OUT = Path(__file__).resolve().parents[1] / "truth/cases/disc-shaft-rotor/truth/disc-shaft-rotor-truth.yaml"


def rotating_disc() -> dict[str, float]:
    w2 = (SPIN_RPM * math.pi / 30) ** 2
    k = (3 + NU) / 4 * RHO * w2
    c = (1 - NU) / (3 + NU)
    hoop_bore = k * (DISC_B**2 + c * DISC_A**2)
    hoop_rim = k * (DISC_A**2 + c * DISC_B**2)
    return {"bore_hoop_stress_mpa": hoop_bore * 1e-6, "rim_growth_mm": DISC_B * hoop_rim / E * 1e3,
            "bore_growth_mm": DISC_A * hoop_bore / E * 1e3}


def shaft_section() -> tuple[float, float]:
    area = math.pi * SHAFT_D**2 / 4
    inertia = math.pi * SHAFT_D**4 / 64
    return area, inertia


def clamped_modes() -> list[float]:
    area, inertia = shaft_section()
    return [b * b / (2 * math.pi * SHAFT_L**2) * math.sqrt(E * inertia / (RHO * area)) for b in CC_ROOTS]


def disc_mass() -> float:
    return RHO * math.pi * (DISC_B**2 - DISC_A**2) * DISC_T


def jeffcott_first_critical_rpm() -> float:
    """Pinned-pinned uniform beam with a point mass M at midspan, symmetric mode. On 0 <= x <= L/2, w = A sin bx + C sinh bx;
    w'(L/2) = 0 and EI w'''(L/2-) = -M w^2 w(L/2) / 2 give the frequency equation solved here."""
    area, inertia = shaft_section()
    m, h = disc_mass(), SHAFT_L / 2

    def residual(beta: float) -> float:
        omega2 = beta**4 * E * inertia / (RHO * area)
        a, c = math.cosh(beta * h), -math.cos(beta * h)  # slope condition: A cos(bh) + C cosh(bh) = 0
        w = a * math.sin(beta * h) + c * math.sinh(beta * h)
        w3 = -a * beta**3 * math.cos(beta * h) + c * beta**3 * math.cosh(beta * h)
        return E * inertia * w3 + m * omega2 * w / 2

    lo = 1e-3
    hi = math.pi / SHAFT_L * 0.999  # below the bare beam's first root
    beta = optimize.brentq(residual, lo, hi, xtol=1e-14)
    omega = beta**2 * math.sqrt(E * inertia / (RHO * area))
    return omega * 30 / math.pi


def main() -> None:
    disc = rotating_disc()
    modes = clamped_modes()
    out = {
        "material": {"E_Pa": E, "nu": NU, "rho_kg_m3": RHO},
        "shaft": {"diameter_mm": SHAFT_D * 1e3, "length_mm": SHAFT_L * 1e3, "volume_mm3": shaft_section()[0] * SHAFT_L * 1e9},
        "disc": {"bore_mm": 2 * DISC_A * 1e3, "outer_mm": 2 * DISC_B * 1e3, "thickness_mm": DISC_T * 1e3,
                 "volume_mm3": math.pi * (DISC_B**2 - DISC_A**2) * DISC_T * 1e9, "mass_kg": disc_mass()},
        "spin_test": {"rpm": SPIN_RPM, **disc},
        "clamped_shaft_modes_hz": {"bending_1": modes[0], "bending_2": modes[1]},
        "rotor": {"first_critical_rpm": jeffcott_first_critical_rpm()},
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(yaml.safe_dump(out, sort_keys=False), encoding="utf-8")
    print(yaml.safe_dump(out, sort_keys=False))


if __name__ == "__main__":
    main()
