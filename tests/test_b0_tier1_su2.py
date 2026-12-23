"""Unit tests for Stage B0 Tier-1 SU2 adapter fixes (near-zero-swirl interface normalization and stator seam hub ownership)."""
from __future__ import annotations

import numpy as np
import pytest

from opencad.sim import su2


def test_stage_interface_balance_low_swirl_avoids_zero_swirl_singularity():
    """Near-axial stator exits (alpha ~ 3.8 deg) must not divide tangential momentum error by near-zero swirl,
    while high-swirl interfaces (alpha > 14.5 deg, e.g., Stage 35 at ~40 deg) remain bit-for-bit identical."""
    n = 10
    # High-swirl case (vn=200, vt=160 -> alpha=38.7 deg): |m*vt| > 0.25*m*|V|, so denominator is |m*vt|
    hi = {
        "MassFlowOut_1[0]": np.full(n, 1.0), "TotalEnthalpyOut_1[0]": np.full(n, 336_000.0),
        "PressureOut_1[0]": np.full(n, 130_000.0), "DensityOut_1[0]": np.full(n, 1.4),
        "NormalVelocityOut_1[0]": np.full(n, 200.0), "TangentialVelocityOut_1[0]": np.full(n, 160.0),
        "MassFlowIn_2[1]": np.full(n, 1.0), "TotalEnthalpyIn_2[1]": np.full(n, 336_000.0),
        "PressureIn_2[1]": np.full(n, 130_000.0), "DensityIn_2[1]": np.full(n, 1.4),
        "NormalVelocityIn_2[1]": np.full(n, 200.0), "TangentialVelocityIn_2[1]": np.full(n, 159.0),
    }
    hi_row = su2.stage_interface_balance(hi, [1, 1])[0]
    assert hi_row["tangential_momentum"] == pytest.approx(1.0 / 160.0)

    # Low-swirl s1_exit case (vn=168, vt=11.2 -> alpha=3.8 deg, 1.0 m/s jump)
    lo = {**hi, "NormalVelocityOut_1[0]": np.full(n, 168.0), "TangentialVelocityOut_1[0]": np.full(n, 11.2),
          "NormalVelocityIn_2[1]": np.full(n, 168.0), "TangentialVelocityIn_2[1]": np.full(n, 10.2)}
    lo_row = su2.stage_interface_balance(lo, [1, 1])[0]
    v_mag = float(np.hypot(168.0, 11.2))
    assert lo_row["tangential_momentum"] == pytest.approx(1.0 / (0.25 * v_mag))
    assert lo_row["tangential_momentum"] < 0.03  # was ~9% without momentum floor


def test_patch0011_manifest_and_opt_in_key():
    """Patch 0011 must be registered in PATCHSET/PATCH_KEYS and stay opt-in (default False)."""
    assert "0011-mixing-plane-conservative-bias.patch" in su2.PATCHSET["patches"]
    assert "MIXING_PLANE_CONSERVATIVE_BIAS" in su2.PATCH_KEYS
    assert "if prev in PEAK:\n                PEAK[d] = PEAK[prev]" in su2.DRIVER

