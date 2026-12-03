import gzip
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import spatial


def test_two_real_ladders_on_identical_historical_sites():
    receipt = spatial.replay(spatial.read_fixture())
    old, new = (receipt["ladders"][n] for n in ("120", "121"))
    fixed = old["historical_393_polyline_sites"]
    assert fixed["gci_sha256_f64le"] == "2cbd61e15f5193fb756256d7aa69fb54f521eb95842f885dbae5a693f3049ecb"
    assert fixed["resolved_sha256_u8"] == "6cfd275f2a944a63fb566fc6d3a67a15251d152ab8b98ad812b5d5ab8341ef54"
    assert new["historical_393_polyline_sites"]["unresolved"] == 243
    assert new["historical_393_polyline_sites"]["above_tolerance"] == 190
    canonical = new["canonical"]["full"]
    assert canonical["mean_numerically_resolved"] is True
    assert canonical["status"] == "unresolved" and canonical["unresolved_knots"] == 941
    assert canonical["knots"] == 1493 and canonical["checked_intervals"] == 0
    assert new["polyline"]["full"]["status"] == "unavailable"
    assert new["polyline"]["common_only"]["unresolved_knots"] == 949


def test_linear_curve_with_equal_support_and_with_short_coarse_curve():
    labels = spatial.LADDERS["121"]
    profiles = {}
    for label, cells in zip(labels, (100, 160, 250), strict=True):
        profiles[label] = {"cells": cells, "canonical": [-1, 0, 1], "htc": [9, 10, 11]}
    full = spatial.assess_chart(profiles, labels, "canonical")["full"]
    assert full["resolved"] and full["checked_intervals"] == 2
    profiles[labels[0]].update(canonical=[-0.5, 0, 0.5], htc=[9.5, 10, 10.5])
    result = spatial.assess_chart(profiles, labels, "canonical")
    assert result["full"]["status"] == "unavailable"
    assert result["missing_from_finest_um"] == [500, 500]
    assert result["common_only"]["resolved"] and result["common_only"]["checked_intervals"] == 2


def test_modified_fixture_fails_its_pin(tmp_path):
    other = tmp_path / "different.gz"
    other.write_bytes(gzip.compress(b"{}"))
    with pytest.raises(ValueError, match="Different MUR235 spatial fixture"):
        spatial.read_fixture(other)
