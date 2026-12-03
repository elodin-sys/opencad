import runpy
import struct
from pathlib import Path

import numpy as np
import pytest

CHECK = runpy.run_path(str(Path(__file__).with_name("check.py")))


def test_physical_move_preserves_winding_and_other_markers():
    moved = CHECK["MOVED"]
    still = (247, 248, 250, 251)
    old = {"hub_leak1": np.array([moved]), "hub_static1": np.array([still])}
    new = {"hub_leak1": np.empty((0, 4), dtype=int), "hub_static1": np.array([still, moved])}
    CHECK["verify_move"](old, new)
    for wrong in (old, {**new, "hub_static1": np.array([still, moved[::-1]])}):
        with pytest.raises(ValueError, match="assignment or winding"):
            CHECK["verify_move"](old, wrong)


def test_swapped_and_truncated_returns_are_unavailable(tmp_path):
    with pytest.raises(ValueError, match="Swapped"):
        CHECK["issue_record"](tmp_path, "new", {"role": "old"})
    path = tmp_path / "restart_0.dat"
    fields = CHECK["FIELDS"]
    n = 4
    header = struct.pack("<5i", 535532, len(fields), n, 0, 0)
    path.write_bytes(
        header + b"".join(name.encode().ljust(33, b"\0") for name in fields) + bytes(8 * len(fields) * (n - 1))
    )
    with pytest.raises(ValueError, match="truncated"):
        CHECK["field"](path, np.zeros((n, 3)))


def test_healthy_stationary_control_survives_primary_repair(monkeypatch):
    assess = CHECK["assess_wall"]
    l, r = np.array([2331, 2442, 11]), np.array([2441, 2552, 12])
    monkeypatch.setitem(assess.__globals__, "seam", lambda points, patches: (l, r, np.eye(3)))
    points = np.zeros((2553, 3))
    state = np.zeros((2553, 13))
    state[:, 3] = 1.0
    patches = {"hub_static1": np.r_[l, r], "hub_leak1": np.array([2331, 2441]), "hub1": np.array([], dtype=int)}
    healthy = assess(points, patches, state, "new")
    assert healthy["primary_pass"] and not healthy["stationary_violations"]
    state[[2442, 2552], 4] = 0.001
    bad_control = assess(points, patches, state, "new")
    assert not bad_control["primary_pass"] and bad_control["stationary_violations"] == ["2442/2552"]
    state[[2442, 2552], 4] = 0
    state[[11, 12], 4] = 0.001
    bad_other = assess(points, patches, state, "new")
    assert bad_other["stationary_violations"] == ["11/12"]
