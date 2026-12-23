"""Verified temperature-dependent material cards and structural/creep/burst evaluators.

Primary datasheet sources:
- IN713LC: Nickel Institute / INCO Publication 393, *High-Temperature High-Strength Nickel Base Alloys*
  (updated June 2021), Tables 3-7, 9, 10 (Alloy 713LC, Ref. No. 2); SAE AMS 5377; TCA-713LC foundry cert.
- 2618-T61: MIL-HDBK-5J Table 3.2.13.0(c) (AMS 4132 / AMS-A-22771 hand forgings, S-basis LT <= 76.2 mm);
  Aluminum Association elevated-temperature typical curves; DTIC AD0801499.
- Ti-6Al-4V (annealed): Navier Materials Library `material://navier/ti-6al-4v#annealed`,
  MIL-HDBK-5J §5.4.1 & Fig. 5.4.1.1.4, SAE AMS 4928, TIMET TIMETAL 6-4 Datasheet TMC-0150.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

TempTable = tuple[tuple[float, float], ...]
TempUnit = Literal["K", "C"]

KELVIN_OFFSET = 273.15
RT_LOWER_TOLERANCE_C = 5.0  # allow 20 C queries against 21 C (70 F) or 24 C (75 F) room-temperature anchors

# IN713LC Larson-Miller stress-rupture correlation (Pub. 393 Tables 9 & 10 + TCA-713LC, C = 20, K, hours, MPa):
# P_LM = T_K * (log10(t_h) + 20) * 1e-3 = a * (log10(sigma))^2 + b * log10(sigma) + c
IN713LC_LM_C = 20.0
IN713LC_LM_COEFFS: tuple[float, float, float] = (-4.3274, 12.6228, 20.5778)
IN713LC_LM_MIN_STRESS_MPA = 50.0

IN713LC_RUPTURE_POINTS: tuple[dict[str, float | str], ...] = (
    {"temp_c": 760.0, "life_h": 100.0, "stress_mpa": 550.0, "basis": "typical", "source": "INCO Pub. 393 Table 9"},
    {"temp_c": 760.0, "life_h": 1000.0, "stress_mpa": 415.0, "basis": "typical", "source": "INCO Pub. 393 Table 10"},
    {"temp_c": 816.0, "life_h": 100.0, "stress_mpa": 425.0, "basis": "typical", "source": "INCO Pub. 393 Table 9"},
    {"temp_c": 816.0, "life_h": 1000.0, "stress_mpa": 325.0, "basis": "typical", "source": "INCO Pub. 393 Table 10"},
    {"temp_c": 871.0, "life_h": 100.0, "stress_mpa": 295.0, "basis": "typical", "source": "INCO Pub. 393 Table 9"},
    {"temp_c": 871.0, "life_h": 1000.0, "stress_mpa": 240.0, "basis": "typical", "source": "INCO Pub. 393 Table 10"},
    {"temp_c": 980.0, "life_h": 83.2, "stress_mpa": 152.0, "basis": "typical", "source": "TCA-713LC (DM_TCA-713LC_2026)"},
    {"temp_c": 982.0, "life_h": 30.0, "stress_mpa": 151.7, "basis": "s_basis", "source": "SAE AMS 5377 min"},
)


def _scale_table(table: TempTable, rt_scaled: float) -> TempTable:
    """Scale an elevated-temperature typical curve by the room-temperature minimum-to-typical ratio."""
    ratio = rt_scaled / table[0][1]
    return tuple((t, round(v * ratio, 2)) for t, v in table)


@dataclass(frozen=True)
class MaterialCard:
    """Verified temperature-dependent thermophysical and strength table for an aerospace alloy."""

    name: str
    specification: str
    sources: tuple[str, ...]
    density_kg_m3: float
    density_range_kg_m3: tuple[float, float]
    poisson_ratio: float
    reference_temp_c: float
    modulus_gpa: TempTable
    cte_per_k: TempTable
    conductivity_w_m_k: TempTable
    yield_mpa: dict[str, TempTable]
    uts_mpa: dict[str, TempTable]
    specific_heat_j_kg_k: TempTable = ()
    solidus_c: float | None = None
    liquidus_c: float | None = None
    notes: str = ""


_IN713LC_YIELD_TYPICAL: TempTable = (
    (21.0, 750.0),
    (538.0, 760.0),
    (649.0, 785.0),
    (760.0, 760.0),
    (871.0, 580.0),
    (982.0, 281.0),
)
_IN713LC_UTS_TYPICAL: TempTable = (
    (21.0, 895.0),
    (538.0, 895.0),
    (649.0, 1085.0),
    (760.0, 950.0),
    (871.0, 750.0),
    (982.0, 470.0),
)

_AL2618_YIELD_TYPICAL: TempTable = (
    (24.0, 372.0),
    (100.0, 372.0),
    (149.0, 303.0),
    (204.0, 179.0),
)
_AL2618_UTS_TYPICAL: TempTable = (
    (24.0, 441.0),
    (100.0, 427.0),
    (149.0, 345.0),
    (204.0, 221.0),
)

_TI64_YIELD_TYPICAL: TempTable = (
    (20.0, 910.0),
    (100.0, 790.0),
    (200.0, 690.0),
    (300.0, 610.0),
)
_TI64_UTS_TYPICAL: TempTable = (
    (20.0, 960.0),
    (100.0, 870.0),
    (200.0, 800.0),
    (300.0, 750.0),
)

MATERIALS: dict[str, MaterialCard] = {
    "IN713LC": MaterialCard(
        name="IN713LC",
        specification="SAE AMS 5377 / UNS N07713 (vacuum-melted, vacuum-cast, as-cast)",
        sources=(
            "Nickel Institute / INCO Publication 393 (updated June 2021), Tables 3-7, 9, 10 (Alloy 713LC, Ref. No. 2)",
            "SAE AMS 5377 (RT tensile minimums 690/758 MPa; 982 C / 151.7 MPa >= 30 h stress-rupture)",
            "TCA-713LC as-cast foundry report (DM_TCA-713LC_2026: 980 C / 152 MPa -> 83.2 h)",
        ),
        density_kg_m3=8000.0,
        density_range_kg_m3=(7910.0, 8000.0),
        poisson_ratio=0.30,
        reference_temp_c=20.0,
        modulus_gpa=(
            (21.0, 197.0),
            (93.0, 194.0),
            (204.0, 186.0),
            (316.0, 183.0),
            (427.0, 178.0),
            (538.0, 172.0),
            (649.0, 165.0),
            (760.0, 159.0),
            (871.0, 149.0),
            (982.0, 136.0),
        ),
        cte_per_k=(
            (93.0, 10.1e-6),
            (204.0, 12.6e-6),
            (316.0, 13.7e-6),
            (427.0, 14.9e-6),
            (538.0, 15.8e-6),
            (649.0, 16.0e-6),
            (760.0, 16.2e-6),
            (871.0, 16.7e-6),
            (982.0, 17.0e-6),
            (1093.0, 18.9e-6),
        ),
        conductivity_w_m_k=(
            (21.0, 10.2),
            (93.0, 10.7),
            (204.0, 12.1),
            (316.0, 13.7),
            (427.0, 15.3),
            (538.0, 16.7),
            (649.0, 18.3),
            (760.0, 20.0),
            (871.0, 21.7),
            (982.0, 23.1),
            (1093.0, 25.3),
        ),
        specific_heat_j_kg_k=((20.0, 450.0), (870.0, 620.0)),
        yield_mpa={
            "typical": _IN713LC_YIELD_TYPICAL,
            "s_basis": _scale_table(_IN713LC_YIELD_TYPICAL, 690.0),
        },
        uts_mpa={
            "typical": _IN713LC_UTS_TYPICAL,
            "s_basis": _scale_table(_IN713LC_UTS_TYPICAL, 758.0),
        },
        solidus_c=1265.0,
        liquidus_c=1315.0,
        notes=(
            "Default density 8,000 kg/m3 is the conservative upper bound for low-carbon heats "
            "(typical 7,910 kg/m3). S-basis elevated curves scale Pub. 393 typicals by AMS 5377 RT minimums."
        ),
    ),
    "2618-T61": MaterialCard(
        name="2618-T61",
        specification="AMS 4132 / AMS-A-22771 / ASTM B247 hand forgings (LT <= 76.2 mm)",
        sources=(
            "MIL-HDBK-5J Table 3.2.13.0(c) (AMS 4132 S-basis LT <= 3.00 in: Fty = 42 ksi = 289.6 MPa, Ftu = 55 ksi = 379.2 MPa)",
            "Aluminum Association typical elevated-temperature properties (MatWeb / Aluminum Standards and Data)",
            "DTIC AD0801499 (Mechanical Properties of 2618 Aluminum Alloy, RT-204 C exposure and creep)",
        ),
        density_kg_m3=2760.0,
        density_range_kg_m3=(2760.0, 2760.0),
        poisson_ratio=0.33,
        reference_temp_c=20.0,
        modulus_gpa=((24.0, 74.5),),
        cte_per_k=((100.0, 22.3e-6),),
        conductivity_w_m_k=((24.0, 146.0),),
        yield_mpa={
            "typical": _AL2618_YIELD_TYPICAL,
            "s_basis": _scale_table(_AL2618_YIELD_TYPICAL, 289.58),
        },
        uts_mpa={
            "typical": _AL2618_UTS_TYPICAL,
            "s_basis": _scale_table(_AL2618_UTS_TYPICAL, 379.21),
        },
        solidus_c=549.0,
        notes=(
            "MIL-HDBK-5J RT modulus is 73.8 GPa (10.7 Msi); AA typical is 74.5 GPa. "
            "Size Revision B hubs against the AMS 4132 S-basis LT column (not AA typicals)."
        ),
    ),
    "Ti-6Al-4V": MaterialCard(
        name="Ti-6Al-4V",
        specification="AMS 4928 / ASTM B348 annealed bar & MIL-HDBK-5J §5.4.1 annealed",
        sources=(
            "Navier Materials Library material://navier/ti-6al-4v#annealed",
            "MIL-HDBK-5J §5.4.1 & Fig. 5.4.1.1.4 (annealed modulus E(T), sheet A-basis 869/924 MPa)",
            "SAE AMS 4928 (annealed bar RT minimums: Fty = 828 MPa, Ftu = 895 MPa)",
            "TIMET TIMETAL 6-4 Datasheet TMC-0150 (elevated-temperature typical tensile curves)",
        ),
        density_kg_m3=4430.0,
        density_range_kg_m3=(4420.0, 4430.0),
        poisson_ratio=0.31,
        reference_temp_c=20.0,
        modulus_gpa=(
            (20.0, 110.3),
            (93.0, 105.4),
            (149.0, 101.4),
            (204.0, 97.6),
        ),
        cte_per_k=((20.0, 8.6e-6), (150.0, 9.0e-6)),
        conductivity_w_m_k=((20.0, 6.6), (315.0, 10.6)),
        specific_heat_j_kg_k=((20.0, 580.0),),
        yield_mpa={
            "typical": _TI64_YIELD_TYPICAL,
            "s_basis": _scale_table(_TI64_YIELD_TYPICAL, 828.0),
            "a_basis": _scale_table(_TI64_YIELD_TYPICAL, 869.0),
        },
        uts_mpa={
            "typical": _TI64_UTS_TYPICAL,
            "s_basis": _scale_table(_TI64_UTS_TYPICAL, 895.0),
            "a_basis": _scale_table(_TI64_UTS_TYPICAL, 924.0),
        },
        notes="Poisson's ratio harmonized to 0.31 per MIL-HDBK-5J and TIMET TMC-0150.",
    ),
}

_ALLOY_ALIASES: dict[str, str] = {
    "in713lc": "IN713LC",
    "alloy713lc": "IN713LC",
    "inconel713lc": "IN713LC",
    "ams5377": "IN713LC",
    "unsn07713": "IN713LC",
    "2618": "2618-T61",
    "2618t61": "2618-T61",
    "al2618t61": "2618-T61",
    "aa2618t61": "2618-T61",
    "ams4132": "2618-T61",
    "ti6al4v": "Ti-6Al-4V",
    "ti6al4vannealed": "Ti-6Al-4V",
    "ti64": "Ti-6Al-4V",
    "ti64annealed": "Ti-6Al-4V",
    "ams4928": "Ti-6Al-4V",
}

_BASIS_ALIASES: dict[str, str] = {
    "s_basis": "s_basis",
    "s-basis": "s_basis",
    "s": "s_basis",
    "min": "s_basis",
    "minimum": "s_basis",
    "typical": "typical",
    "typ": "typical",
    "a_basis": "a_basis",
    "a-basis": "a_basis",
    "a": "a_basis",
}


def get_material(alloy: str) -> MaterialCard:
    """Resolve an alloy name or common alias to its verified `MaterialCard`."""
    if alloy in MATERIALS:
        return MATERIALS[alloy]
    key = re.sub(r"[^a-z0-9]", "", alloy.lower())
    canonical = _ALLOY_ALIASES.get(key)
    if canonical is None:
        known = ", ".join(sorted(MATERIALS))
        raise KeyError(f"unknown alloy {alloy!r}; supported alloys: {known}")
    return MATERIALS[canonical]


def _normalize_basis(basis: str, available: dict[str, TempTable], alloy_name: str) -> str:
    key = _BASIS_ALIASES.get(basis.strip().lower())
    if key is None or key not in available:
        opts = ", ".join(sorted(available))
        raise ValueError(f"basis {basis!r} is not available for {alloy_name}; choose from {opts}")
    return key


def interpolate_property(table: TempTable, temp_c: float, *, clamp: bool = False) -> float:
    """Piecewise-linear interpolation on an ascending `(temp_c, value)` table.

    Single-point constant properties return their constant value directly. Multi-point tables reject
    out-of-range extrapolation unless `clamp=True`, with a 5 C room-temperature tolerance below the
    lowest anchor so 20 C queries work cleanly against 21 C (70 F) or 24 C (75 F) datasheet anchors.
    """
    if not table:
        raise ValueError("property table is empty")
    if len(table) == 1:
        return float(table[0][1])
    t = float(temp_c)
    t_min, t_max = table[0][0], table[-1][0]
    if t < t_min:
        if clamp or (t_min <= 30.0 and t >= t_min - RT_LOWER_TOLERANCE_C):
            return float(table[0][1])
        raise ValueError(f"temperature {t:g} C is below tabulated range [{t_min:g}, {t_max:g}] C")
    if t > t_max:
        if clamp:
            return float(table[-1][1])
        raise ValueError(f"temperature {t:g} C exceeds tabulated range [{t_min:g}, {t_max:g}] C")
    for (t0, v0), (t1, v1) in pairwise(table):
        if t <= t1:
            if t1 == t0:
                return float(v1)
            frac = (t - t0) / (t1 - t0)
            return float(v0 + frac * (v1 - v0))
    return float(table[-1][1])


def modulus_gpa(alloy: str, temp_c: float, *, clamp: bool = False) -> float:
    """Dynamic/Young's modulus E(T) in GPa."""
    return interpolate_property(get_material(alloy).modulus_gpa, temp_c, clamp=clamp)


def cte_per_k(alloy: str, temp_c: float, *, clamp: bool = False) -> float:
    """Mean coefficient of thermal expansion alpha(T) in 1/K."""
    return interpolate_property(get_material(alloy).cte_per_k, temp_c, clamp=clamp)


def conductivity_w_m_k(alloy: str, temp_c: float, *, clamp: bool = False) -> float:
    """Thermal conductivity k(T) in W/(m*K)."""
    return interpolate_property(get_material(alloy).conductivity_w_m_k, temp_c, clamp=clamp)


def yield_strength_mpa(alloy: str, temp_c: float, basis: str = "s_basis", *, clamp: bool = False) -> float:
    """0.2% offset yield strength in MPa on the requested design basis (`s_basis`, `typical`, `a_basis`)."""
    card = get_material(alloy)
    key = _normalize_basis(basis, card.yield_mpa, card.name)
    return interpolate_property(card.yield_mpa[key], temp_c, clamp=clamp)


def uts_mpa(alloy: str, temp_c: float, basis: str = "s_basis", *, clamp: bool = False) -> float:
    """Ultimate tensile strength in MPa on the requested design basis (`s_basis`, `typical`, `a_basis`)."""
    card = get_material(alloy)
    key = _normalize_basis(basis, card.uts_mpa, card.name)
    return interpolate_property(card.uts_mpa[key], temp_c, clamp=clamp)


def robinson_burst_margin(mean_hoop_mpa: float, uts_mpa: float, utilization: float = 0.8) -> float:
    """Robinson disc burst speed margin: `sqrt(utilization * uts_mpa / mean_hoop_mpa)`.

    Since centrifugal stress scales with omega^2, the returned multiple is the ratio of predicted
    burst speed to the speed at which `mean_hoop_mpa` was evaluated (e.g. >= 1.4x overspeed).
    """
    if mean_hoop_mpa <= 0:
        raise ValueError(f"mean_hoop_mpa must be positive, got {mean_hoop_mpa}")
    if uts_mpa <= 0:
        raise ValueError(f"uts_mpa must be positive, got {uts_mpa}")
    if not (0 < utilization <= 1.0):
        raise ValueError(f"utilization must be in (0, 1], got {utilization}")
    return math.sqrt(utilization * uts_mpa / mean_hoop_mpa)


def in713lc_larson_miller_life_h(
    stress_mpa: float,
    temp_c: float,
    scatter_factor: float = 1.0,
    *,
    strength_knockdown: float = 1.0,
) -> float:
    """IN713LC creep-rupture life in hours from the Nickel Institute / INCO Pub. 393 Larson-Miller fit.

    Uses `P_LM = T_K * (log10(t_h) + 20) * 1e-3` with quadratic fit over 152-550 MPa:
    `P_LM(sigma) = -4.3274 * (log10(sigma))^2 + 12.6228 * log10(sigma) + 20.5778`.

    Parameters
    ----------
    stress_mpa:
        Applied tensile/centrifugal stress in MPa.
    temp_c:
        Metal temperature in degrees Celsius.
    scatter_factor:
        Life scatter divisor (>= 1.0); returns `typical_life_h / scatter_factor`.
    strength_knockdown:
        Optional cast-scatter stress strength multiplier in (0, 1] (e.g. `0.85` for a -15% cast
        strength knockdown, evaluating the curve at `stress_mpa / strength_knockdown`).
    """
    if stress_mpa <= 0:
        raise ValueError(f"stress_mpa must be positive, got {stress_mpa}")
    temp_k = float(temp_c) + KELVIN_OFFSET
    if temp_k <= 0:
        raise ValueError(f"temp_c must be above absolute zero, got {temp_c}")
    if scatter_factor < 1.0:
        raise ValueError(
            f"scatter_factor is a life divisor >= 1.0 (got {scatter_factor}); "
            "pass strength_knockdown in (0, 1] for a stress strength knockdown"
        )
    if not (0 < strength_knockdown <= 1.0):
        raise ValueError(f"strength_knockdown must be in (0, 1], got {strength_knockdown}")
    eff_stress = float(stress_mpa) / float(strength_knockdown)
    if eff_stress < IN713LC_LM_MIN_STRESS_MPA:
        raise ValueError(
            f"effective stress {eff_stress:g} MPa is below the monotonic correlation floor "
            f"({IN713LC_LM_MIN_STRESS_MPA:g} MPa)"
        )
    a, b, c = IN713LC_LM_COEFFS
    log_s = math.log10(eff_stress)
    p_lm = a * log_s * log_s + b * log_s + c
    log10_life = p_lm * 1000.0 / temp_k - IN713LC_LM_C
    return (10.0 ** log10_life) / float(scatter_factor)


def yield_utilization(
    stress_mpa: float,
    alloy: str,
    temp_c: float,
    basis: str = "s_basis",
    *,
    clamp: bool = False,
) -> float:
    """Ratio `stress_mpa / sigma_y(alloy, temp_c, basis)` (design limit <= 0.90)."""
    if stress_mpa < 0:
        raise ValueError(f"stress_mpa must be non-negative, got {stress_mpa}")
    sy = yield_strength_mpa(alloy, temp_c, basis=basis, clamp=clamp)
    return float(stress_mpa) / sy


def format_calculix_material_card(
    alloy: str,
    *,
    name: str | None = None,
    temp_unit: TempUnit = "K",
    density_kg_m3: float | None = None,
    include_thermal: bool = True,
    elset: str | None = None,
) -> str:
    """Format a CalculiX `*MATERIAL` card (SI: Pa, kg/m3, 1/K, W/(m*K), J/(kg*K)) with T-dependent tables."""
    if temp_unit not in ("K", "C"):
        raise ValueError(f"temp_unit must be 'K' or 'C', got {temp_unit!r}")
    card = get_material(alloy)
    mat_name = name or re.sub(r"[^A-Za-z0-9_]", "_", card.name).upper()
    rho = float(density_kg_m3 if density_kg_m3 is not None else card.density_kg_m3)
    if rho <= 0:
        raise ValueError(f"density_kg_m3 must be positive, got {rho}")

    def _temp(tc: float) -> float:
        return tc + KELVIN_OFFSET if temp_unit == "K" else tc

    lines = [
        f"** Verified material card: {card.name} ({card.specification})",
        *(f"** Source: {src}" for src in card.sources),
        f"** Units: Pa, kg/m3, 1/K, W/(m*K), J/(kg*K), temperature in {temp_unit}",
        f"*MATERIAL, NAME={mat_name}",
        "*DENSITY",
        f"{rho:.9e}",
        "*ELASTIC",
    ]
    for tc, e_gpa in card.modulus_gpa:
        e_pa = e_gpa * 1e9
        if len(card.modulus_gpa) > 1:
            lines.append(f"{e_pa:.9e},{card.poisson_ratio:.6f},{_temp(tc):.2f}")
        else:
            lines.append(f"{e_pa:.9e},{card.poisson_ratio:.6f}")

    lines.append(f"*EXPANSION, ZERO={_temp(card.reference_temp_c):.9e}")
    for tc, alpha in card.cte_per_k:
        if len(card.cte_per_k) > 1:
            lines.append(f"{alpha:.9e},{_temp(tc):.2f}")
        else:
            lines.append(f"{alpha:.9e}")

    if include_thermal and card.conductivity_w_m_k:
        lines.append("*CONDUCTIVITY")
        for tc, k in card.conductivity_w_m_k:
            if len(card.conductivity_w_m_k) > 1:
                lines.append(f"{k:.9e},{_temp(tc):.2f}")
            else:
                lines.append(f"{k:.9e}")
        if card.specific_heat_j_kg_k:
            lines.append("*SPECIFIC HEAT")
            for tc, cp in card.specific_heat_j_kg_k:
                if len(card.specific_heat_j_kg_k) > 1:
                    lines.append(f"{cp:.9e},{_temp(tc):.2f}")
                else:
                    lines.append(f"{cp:.9e}")

    if elset is not None:
        lines.append(f"*SOLID SECTION, ELSET={elset}, MATERIAL={mat_name}")

    return "\n".join(lines) + "\n"
