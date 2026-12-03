"""Invalid one-step native and paired evidence must stay unavailable."""
import hashlib
import json
import sys
from pathlib import Path

import pytest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rotor37_wall_startup import one_update


def fixture(tmp_path):
    files = {
        "history.csv": '"Inner_Iter", "mass"\n0,20.31\n',
        "step.cfg": "ITER= 1\nRESTART_SOL= YES\nKIND_TURB_MODEL= SA\nINLET_FILENAME= inlet_leak.dat\n"
                    "MARKER_GILES= ( outlet, STATIC_PRESSURE_1D, 138805.228, 0 )\n",
        "log.su2": "Read flow solution from: initial.dat.\nExit Success (SU2_CFD)",
        "restart.dat": "placeholder for identity checking",
    }
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    ranks = {str(i): {"first_ticks": 5, "ticks": 10, "pid": i + 1} for i in range(8)}
    return {"arm": "stock", "admissible": True, "registration": "a" * 64,
            "history_first_and_only": {"Inner_Iter": 0, "mass": 20.31},
            "native_guest": {"ret": 0, "fault": None, "all_eight_active": True,
                             "ranks": ranks, "elf_sha256": "b" * 64},
            "outputs": {key: hashlib.sha256(text.encode()).hexdigest() for key, text in files.items()}}


def test_one_update_refuses_changed_history_and_second_row(tmp_path):
    record = fixture(tmp_path)
    assert one_update.issue_inputs(tmp_path, record, "stock")[0] == tmp_path / "restart.dat"
    history = tmp_path / "history.csv"
    history.write_text(history.read_text() + "1,20.31\n")
    with pytest.raises(ValueError, match="changed"):
        one_update.issue_inputs(tmp_path, record, "stock")
    record["outputs"]["history.csv"] = hashlib.sha256(history.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="one native history row"):
        one_update.issue_inputs(tmp_path, record, "stock")


def test_swapped_or_inactive_arm_is_refused(tmp_path):
    rec = fixture(tmp_path)
    with pytest.raises(ValueError, match="wrong arm"):
        one_update.issue_inputs(tmp_path, rec, "variant")
    rec["native_guest"]["ranks"].pop("7")
    with pytest.raises(ValueError, match="exit evidence"):
        one_update.issue_inputs(tmp_path, rec, "stock")


@pytest.mark.parametrize("field", ["registration", "elf_sha256", "shared_settings_sha256"])
def test_matching_comparison_is_required_for_both_arms(tmp_path, monkeypatch, field):
    path = tmp_path / "pair.json"
    path.write_text(json.dumps({"stock": {}, "variant": {}}))
    pin = hashlib.sha256(path.read_bytes()).hexdigest()
    def arm(_base, _inputs, role, _ref):
        r = dict(registration="a", elf_sha256="b", shared_settings_sha256="c", states={})
        if role == "variant":
            r[field] = "changed"
        return r
    monkeypatch.setattr(one_update, "read_arm", arm)
    with pytest.raises(ValueError, match=field):
        one_update.compare(path, pin)

