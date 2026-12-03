"""Local engineering checks on both signed isothermal-wall jumps."""

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wall_transfer import first_gas_energy


@pytest.mark.parametrize("ratio,wall_jump", [(1., 1.), (.64, 1.), (.64, 0.), (.64, -.001)])
def test_linear_temperature_with_changed_first_height(ratio, wall_jump):
    metal, source_depth, gradient, cv, rho = 301.15, 1.28e-6, 2e6, 717.645, 1.22
    source_wall = metal + wall_jump
    source_first = source_wall + source_depth * gradient
    target_wall = metal + ratio * wall_jump
    # The prior wall correction transfers only its linear shape-function
    # share, 1-ratio, to the gas sampled at the new depth.
    prior_first = source_wall + ratio * source_depth * gradient + (1-ratio)*(target_wall-source_wall)
    prior_energy = rho * (cv*prior_first + 20**2/2 + .3)
    result = first_gas_energy(energy_density=prior_energy, density=rho, first_temperature=prior_first,
                              wall_temperature=target_wall, normal_distance=ratio*source_depth,
                              donor_samples=[(1., source_wall, source_first, source_depth)], cv=cv)
    got_first = (result/rho - 20**2/2 - .3)/cv
    assert math.isclose((got_first-target_wall)/(ratio*source_depth), gradient, rel_tol=1e-12)
    if ratio == 1 or wall_jump == 0:
        assert result == prior_energy


def test_weighted_signed_gradients_and_bad_input():
    args = dict(energy_density=300000., density=1.2, first_temperature=300.,
                wall_temperature=301., normal_distance=.5e-6, cv=717.645)
    samples = [(0.25, 301., 303., 1e-6), (0.75, 302., 300., 2e-6)]
    value = first_gas_energy(**args, donor_samples=samples)
    projected_first = 301. + .5e-6*(.25*2e6 - .75*1e6)
    assert value == pytest.approx(args["energy_density"] + 1.2*717.645*(projected_first-300.))
    for invalid in ([], [(1., 301., 303., 0.)], [(.3, 301., 303., 1e-6)]):
        with pytest.raises(ValueError):
            first_gas_energy(**args, donor_samples=invalid)
