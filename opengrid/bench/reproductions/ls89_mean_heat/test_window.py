"""The short engineering heat-mean decision and its original native controls."""

import gzip
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import window


@pytest.mark.parametrize("arm,code,gci", [("guarded", 0, 0.05548012812760453), ("stock", 1, 0.09715184363745492)])
def test_pinned_native_heat_window(arm, code, gci, capsys):
    assert window.main(["--arm", arm]) == code
    result = json.loads(capsys.readouterr().out)
    assert result["relative_limit"] == 0.056
    assert result["relative_gci"] == pytest.approx(gci, abs=1e-12)
    assert result["mesh_check_passed"] is (code == 0)
    assert result["prior_5_percent_mesh_check_passed"] is False


def test_incomplete_window_or_wrong_observable_cannot_pass():
    fixture = json.loads(gzip.decompress(window.FIXTURE.read_bytes()))
    fixture["updates"] = [21, 22, 23, 24, 26]
    with pytest.raises(ValueError, match="five consecutive"):
        window.evaluate(fixture, "guarded")
    fixture["control"] = "ls-89/MUR235/local-heat-profile"
    with pytest.raises(ValueError, match="Wrong heat control"):
        window.evaluate(fixture, "guarded")


def test_untrusted_return_cannot_pass():
    assert window.main(["--sha256", "0" * 64]) == 2
