import hashlib
import importlib.util
import json
import math
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("stage35_first_update", HERE / "first_update.py")
first_update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(first_update)


def test_both_measured_caps_and_partial_status():
    result = first_update.replay(0.15)
    assert result["instrumented_exit"] == 137
    assert result["instrumented_stage_history_rows"] == result["new_solver_updates"] == 0
    for name in ("AP1", "AP2", "GUARD2"):
        site = result["sites"][name]
        temperatures = [x["independent_measured_K"] for x in site["observations"]]
        estimate = site["frozen_step_estimate"]["temperature_K_at_zero_k"]
        assert min(temperatures) < estimate < max(temperatures)
    healthy = result["sites"]["GUARD1"]
    assert all(row["relaxation"] == 1 for row in healthy["observations"])


def test_use_the_prepared_old_momentum_even_when_the_working_wall_state_differs():
    vectors = json.loads((HERE / "first-gas-update.json").read_bytes())["sites"]["AP1"]
    alpha, state, temperature = first_update.update(vectors, 0.20)
    assert alpha == pytest.approx(vectors["relaxation"])
    assert state == pytest.approx(vectors["accepted"])
    assert temperature == pytest.approx(514.7780774, abs=5e-6)
    wrong = dict(vectors, old=vectors["working"])
    assert abs(first_update.update(wrong, 0.20)[2] - temperature) > 0.01


@pytest.mark.parametrize("cap", [0.0, -0.2, math.inf, math.nan])
def test_invalid_cap_is_refused(cap):
    with pytest.raises(ValueError, match="positive and finite"):
        first_update.replay(cap)


def test_changed_fixture_fails_identity():
    with pytest.raises(ValueError, match="differs"):
        first_update.checked(b"changed", hashlib.sha256(b"original").hexdigest())
