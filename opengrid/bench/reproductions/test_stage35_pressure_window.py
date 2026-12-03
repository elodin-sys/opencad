import csv
import gzip
import importlib.util
import io
import json
from pathlib import Path

import pytest

path = Path(__file__).with_name("stage35_pressure_window.py")
spec = importlib.util.spec_from_file_location("stage35_pressure_window", path)
pressure = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pressure)


def test_original_crossing_and_healthy_adjacent_rows():
    original = gzip.decompress(pressure.FIXTURE.read_bytes()).decode("ascii")
    assert pressure.check(io.StringIO(original), 8339, 24)["pressure_window_passed"]
    complete = pressure.check(io.StringIO(original), 8339, 44)
    assert [row["outer"] for row in complete["out_of_band"]] == [8363, 8367, 8368, 8373, 8379, 8380, 8381]
    assert complete["largest_absolute_error_Pa"] == pytest.approx(764.1264)


def test_earlier_capture_matches_every_byte_of_all_44_terminal_rows(tmp_path):
    source = path.with_name("historical_sources.py")
    spec = importlib.util.spec_from_file_location("historical_pressure_capture", source)
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    original = gzip.decompress(pressure.FIXTURE.read_bytes())
    header, *rows = original.splitlines(keepends=True)
    prefix = header + b"\n" * 8339
    proof = {"portable_44_rows_sha256": pressure.NATIVE_SHA256}
    history = tmp_path / "history.csv"
    history.write_bytes(prefix + b"".join(rows))
    replay.equal_pressure_capture(history, pressure.FIXTURE, proof)
    for changed in (rows[:-1], [rows[0].replace(b"          0,", b"          1,", 1), *rows[1:]]):
        history.write_bytes(prefix + b"".join(changed))
        with pytest.raises(ValueError, match="44 complete native rows"):
            replay.equal_pressure_capture(history, pressure.FIXTURE, proof)


def test_tolerance_boundary_and_missing_or_invalid_measurements():
    header = '"Outer_Iter", "PressureOut_1[1]", "PressureOut_2[1]"\n'
    assert pressure.check(io.StringIO(header + "9, 200000, 99750\n10, 200000, 100250\n"), 9, 2)[
        "pressure_window_passed"
    ]
    for body in ("9, 100000, nan\n", "9, 100000\n", "9, 100000, 99999\n8, 100000, 99999\n"):
        with pytest.raises((ValueError, csv.Error)):
            pressure.check(io.StringIO(header + body), 9, 2)


def test_authentic_final_start_cli_and_candidate(tmp_path):
    import subprocess
    import sys

    command = [sys.executable, "-IB", str(path.with_name("stage35_final_start.py"))]
    healthy = subprocess.run([*command, "--rows", "25"], capture_output=True, check=True)
    assert json.loads(healthy.stdout)["out_of_band"] == []
    candidate = tmp_path / "native.csv"
    candidate.write_bytes(gzip.decompress(path.with_name("public-stage35-final-start.csv.gz").read_bytes()))
    for extra in ([], ["--history", str(candidate)]):
        original = subprocess.run(command + extra, capture_output=True, check=False)
        assert original.returncode == 1
        faults = json.loads(original.stdout)["out_of_band"]
        assert len(faults) == 1 and faults[0]["outer"] == 25
        assert faults[0]["signed_error_Pa"] == pytest.approx(314.8832)
    (tmp_path / "native.csv").write_text('"Outer_Iter","PressureOut_2[1]"\n0,100000\n')
    incomplete = subprocess.run([*command, "--history", str(tmp_path / "native.csv")], capture_output=True, check=False)
    assert incomplete.returncode == 2
