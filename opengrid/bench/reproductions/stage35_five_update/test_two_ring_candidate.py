import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import nominal_pair
from stage35_five_update import two_ring_candidate as candidate


def save(path, obj):
    path.write_text(json.dumps(obj))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_public_candidate_with_partial_evidence_returns_unavailable(tmp_path):
    path = tmp_path / "candidate.json"
    pin = save(path, {"directory": ".", "records": {}})
    cmd = [
        sys.executable,
        "-IB",
        nominal_pair.__file__,
        "--through-twelve",
        "--candidate",
        path,
        "--measurements-sha256",
        pin,
    ]
    for supplied, reason in ((pin, "issue.json"), ("0" * 64, "changed or misattributed")):
        proc = subprocess.run([*cmd[:-1], supplied], capture_output=True, check=False)
        assert proc.returncode == 2
        value = json.loads(proc.stdout)
        assert value["status"] == "unavailable" and reason in value["reason"]


def test_optional_five_is_this_candidates_own_prefix(tmp_path):
    case = tmp_path / "case"
    case.mkdir()
    past = tmp_path / "past"
    past.mkdir()
    outputs = {}
    pins = {}
    old = b"OUTER_ITER= 5\n"
    new = b"OUTER_ITER= 12\n"
    (past / "run.cfg").write_bytes(old)
    (case / "run.cfg").write_bytes(new)
    source = {"../mesh.su2": "different-mesh", "initial_0.dat": "different-transferred-donor"}
    old_inputs = source | {"run.cfg": hashlib.sha256(old).hexdigest()}
    inputs = source | {"run.cfg": hashlib.sha256(new).hexdigest()}
    for name in candidate.check.HISTORIES:
        rows = [b'Outer_Iter,"Observed"\n'] + [f"{i},{99 + i}\n".encode() for i in range(12)]
        for folder, h, raw in ((case, outputs, b"".join(rows)), (past, pins, b"".join(rows[:6]))):
            (folder / name).write_bytes(raw)
            h[name] = hashlib.sha256(raw).hexdigest()
    assert len(candidate.histories(case, outputs, None, inputs)["run.csv"]) == 12
    assert candidate.histories(case, outputs, (past, pins, old_inputs), inputs)["run.csv"][0]["Observed"] == "99"
    with pytest.raises(ValueError, match="different candidate mesh"):
        candidate.histories(case, outputs, (past, pins, old_inputs | {"../mesh.su2": "another-mesh"}), inputs)
    data = (past / "history_0.csv").read_bytes().replace(b"0,99", b"0,89")
    (past / "history_0.csv").write_bytes(data)
    pins["history_0.csv"] = hashlib.sha256(data).hexdigest()
    with pytest.raises(ValueError, match="Different same-candidate five-update native prefix"):
        candidate.histories(case, outputs, (past, pins, old_inputs), inputs)


@pytest.mark.parametrize(
    "thermal,stock,factor,outcome",
    [
        (False, False, 1, "fail"),
        (True, False, 1, "unavailable"),
        (True, True, 1.001, "pass"),
        (True, True, 1.003, "fail"),
    ],
)
def test_protected_status_requires_matched_u12(thermal, stock, factor, outcome, monkeypatch, tmp_path):
    def inspected(path, pin, *, is_stock=False):
        manifest = {"matched_stock_U12": {"path": "stock.json", "sha256": "0" * 64}} if stock else {}
        values = {"rho": 1.2, "T": 310.0, "p": 101000.0}
        protected = {gid: dict(values) for gid in candidate.wall_work.HEALTHY}
        if not is_stock:
            protected["529012"]["T"] *= factor
        return manifest, {"checks": {"thermal": thermal}, "U12_protected_sites": protected}

    monkeypatch.setattr(candidate, "read_packet", inspected)
    observed = candidate.verify(tmp_path / "run.json", "0" * 64)
    assert observed["status"] == outcome
    assert observed["U12_matched_stock_protection"] == ((factor <= 1.002) if stock else None)
    assert observed["candidate_twelve_update_pass"] == {"pass": True, "fail": False, "unavailable": None}[outcome]
