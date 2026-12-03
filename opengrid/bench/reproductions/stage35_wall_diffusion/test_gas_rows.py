"""Independently reported wall projections and data-integrity controls for issue 207."""
from pathlib import Path
import runpy

import pytest


REPLAY = runpy.run_path(str(Path(__file__).with_name("gas_rows.py")))
RAW = REPLAY["SOURCE"].read_bytes()


def test_native_and_two_local_repairs():
    temperatures = REPLAY["replay"](RAW)
    # From the original solver receipt and the independent four-equation calculations.
    expected = {
        "native": (-15.663482909393137, 256.19959780154875),
        "exact_mass_energy": (-15.66342442797524, 256.2004552504506),
        "exact_mass_energy_at_wall_speed": (4.479555306839314, 147.4896291602178),
    }
    for name, pair in expected.items():
        observed = [temperatures[name][g] for g in (8898380, 6660469)]
        assert observed == pytest.approx(pair, abs=1e-10, rel=0)


def test_incomplete_packet_is_refused():
    with pytest.raises(ValueError, match="native return"):
        REPLAY["replay"](RAW[:-1])
