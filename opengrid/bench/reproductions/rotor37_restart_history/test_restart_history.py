import importlib.util
from pathlib import Path

import pytest


spec = importlib.util.spec_from_file_location("restart_history", Path(__file__).with_name("check.py"))
history = importlib.util.module_from_spec(spec)
spec.loader.exec_module(history)


def test_manufactured_uninterrupted_against_original_and_restored():
    original = history.compare(*history.example("original"))
    assert not original["matched"] and original["first_difference"]["global_index"] == 20
    assert original["updates"] == 12 and len(original["differences_per_column"]) == 36
    restored = history.compare(*history.example("restored"))
    assert restored["matched"] and restored["compared_columns"] == 42
    assert restored["first_difference"] is None and restored["last_global_index"] == 31


def test_missing_or_invalid_rows_cannot_match():
    reference, segments, first, count = history.example("restored")
    for candidate in (segments[1:], [segments[1], segments[1]], [""]):
        with pytest.raises(ValueError):
            history.compare(reference, candidate, first, count)
    with pytest.raises(ValueError):
        history.compare(reference, segments, first + 1, count)
    damaged = segments[0].replace("-5.330504261", "nan")
    assert damaged != segments[0]
    with pytest.raises(ValueError, match="nonfinite"):
        history.compare(reference, [damaged, *segments[1:]], first, count)


def test_local_counters_and_all_printed_digits():
    head = "Time_Iter, Outer_Iter, Inner_Iter, Pressure\n"
    ref = head + "0,0,0,1.000\n0,0,1,1.001\n"
    assert history.compare(ref, [head + "0,0,0,1.001\n"], 1, 1)["matched"]
    changed = history.compare(ref, [head + "0,0,0,1.0010\n"], 1, 1)
    assert changed["first_difference"] == {"global_index": 1, "column": "Pressure",
                                           "reference": "1.001", "restart": "1.0010"}
    with pytest.raises(ValueError, match="counter"):
        history.compare(ref, [head + "0,0,1,1.001\n"], 1, 1)
