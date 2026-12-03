import gzip
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("rotor37_patch_check", HERE / "check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


@pytest.mark.parametrize(
    "arm,failed,quiet",
    [
        ("two-step-contact", "momentum_y", False),
        ("masked_contact", "momentum_y", True),
        ("masked_five", "momentum_x", True),
    ],
)
def test_original_native_residuals(arm, failed, quiet, capsys):
    assert check.main(["--arm", arm]) == 1
    result = json.loads(capsys.readouterr().out)
    for reading in result["orders"].values():
        assert reading["failed_components"] == [failed]
        assert reading["quiet_control_passed"] == quiet
        assert reading["squared_ratio_to_stock"]["mass"] < 1


def test_local_passing_control_requires_both_quiet_and_each_equation():
    data = json.loads(gzip.decompress((HERE / "observations.json.gz").read_bytes()))
    for order in check.ORDERS:
        states = data[order]["states"]
        better = {k: [x * 0.5 for x in v] for k, v in states["U51"].items()}
        better[check.QUIET] = states["U51"][check.QUIET].copy()
        assert check.compare(states, "new-native", better)["passed"]
        better[check.QUIET][4] *= 1.01
        assert not check.compare(states, "new-native", better)["passed"]
        del better[check.NEIGHBORS[-1]]
        with pytest.raises(ValueError, match="roster"):
            check.compare(states, "new-native", better)


def test_substituted_native_return_is_unavailable(tmp_path, capsys):
    obs = tmp_path / "spatial-0.txt"
    obs.write_text("R37SPARSE1 " + "1" * 32 + " 0 1 0\n")
    pin = hashlib.sha256(obs.read_bytes()).hexdigest()
    for first in ("0" * 64, pin):
        assert check.main(["--native", str(obs), first, str(obs), pin]) == 2
        assert "unavailable" in json.loads(capsys.readouterr().out)
