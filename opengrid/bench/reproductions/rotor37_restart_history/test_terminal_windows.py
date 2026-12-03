import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("rotor_peak_windows", Path(__file__).with_name("terminal.py"))
terminal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(terminal)


@pytest.mark.parametrize(("arm", "rows", "drop", "failures"), [
    ("coarse", [2000, 2100, 2200, 2279], 4.838086698, []),
    ("fine", [12300, 12400, 12500], 1.953944627451, ["density_residual"]),
])
def test_original_terminal_and_healthy_control(arm, rows, drop, failures):
    source = terminal.load_fixture()[arm]
    result = terminal.check(source)
    assert [c["rows"] for c in result["checks"]] == rows
    assert all(c["failed"] == failures for c in result["checks"])
    assert result["checks"][-1]["residual_drop_decades"] == pytest.approx(drop, rel=0, abs=1e-11)
    assert result["status"] == ("FAIL" if failures else "PASS")
    assert len(source["physical"]) == 5


def test_corrupt_or_incomplete_window(tmp_path):
    bad = tmp_path / "damaged.gz"
    bad.write_bytes(terminal.FIXTURE.read_bytes()[:-1])
    with pytest.raises(ValueError, match="recorded extract"):
        terminal.load_fixture(bad)
    level = terminal.load_fixture()["fine"]
    level["residual"].pop()
    with pytest.raises(ValueError, match="missing native rows"):
        terminal.check(level)
