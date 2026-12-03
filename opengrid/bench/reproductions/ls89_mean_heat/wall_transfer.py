"""Transfer the signed first-interior temperature gradient at an isothermal wall."""

import math


def first_gas_energy(*, energy_density, density, first_temperature, wall_temperature,
                     normal_distance, donor_samples, cv):
    """Correct the target first-cell total energy density, in J/m³.

    Each donor sample is (physical-arclength weight, wall gas K, first gas K,
    projected first-layer distance m). The target wall gas has already been
    transferred with its own signed offset from the imposed wall temperature.
    The returned energy preserves the interpolated first-gas minus wall-gas
    gradient. Target density, momentum and turbulent kinetic energy are fixed.
    """
    target = (energy_density, density, first_temperature, wall_temperature, normal_distance, cv)
    if not all(math.isfinite(x) and x > 0 for x in target):
        raise ValueError("expected positive finite gas state, wall distance and heat capacity")
    samples = tuple(donor_samples)
    if not samples or any(not all(math.isfinite(x) for x in row)
                          or row[0] < 0 or min(row[1:]) <= 0 for row in samples):
        raise ValueError("invalid source weight, temperature or projected wall distance")
    if not math.isclose(math.fsum(w for w, *_ in samples), 1, rel_tol=0, abs_tol=1e-13):
        raise ValueError("physical-arclength weights must sum to one")
    # Difference form also gives exact identity at unchanged, aligned nodes.
    delta = math.fsum(w * ((source_first - first_temperature) + (wall_temperature - source_wall)
                           + (normal_distance / source_distance - 1) * (source_first - source_wall))
                      for w, source_wall, source_first, source_distance in samples)
    result = energy_density + density * cv * delta
    if not math.isfinite(result) or first_temperature + delta <= 0:
        raise ValueError("the transferred first gas temperature must be positive and finite")
    return result
