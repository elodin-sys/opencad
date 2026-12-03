import hashlib
import json
import runpy
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

HERE = Path(__file__).resolve().parent
S = runpy.run_path(str(HERE / "stage35_short_pressure.py"))
ENTRY = HERE / "stage35_pressure_window.py"
BASE = (
    HERE.parents[2] / "results/_spikes/opengrid/_recovery-review/m9-takeover/combined-budget-public-restarts-20261128"
)
V4 = BASE / "stage35-infeasible-ring-control/amd64-short-portable-image-discovery/s35short-3f275a09addc4398"
FINE = BASE / "stage35-d133-follow-on-owner/fine-public-first/input-receipt.json"
PIN = "f71248212497e2fed15c86a465d1752b101589deffc143158c1ecebb671bd3e0"


@pytest.mark.parametrize(
    "name,code,rows,signaled,child",
    [("fine-first-miss", 1, 27, True, -15), ("fine-complete", 1, 44, False, 0), ("healthy-complete", 0, 44, False, 0)],
)
def test_real_foreground_entry(tmp_path, name, code, rows, signaled, child):
    out = tmp_path / "new"
    proc = subprocess.run(
        [sys.executable, "-IB", str(ENTRY), "diagnostic", "replay", name, "--out", str(out)],
        check=False,
        capture_output=True,
        timeout=5,
    )
    assert proc.returncode == code
    r = json.loads(proc.stdout)
    assert r == json.loads((out / "entry-return.json").read_bytes())
    assert (
        r["complete_pressure_rows"] == rows
        and r["sigterm_sent_to_owned_child"] == signaled
        and r["native_or_fixture_exit"] == child
    )
    assert not r["ordinary_or_formal_credit"] and r["provider_operations"] == 0
    if code:
        early = json.loads((out / "pressure/first-exclusion.json").read_bytes())
        assert (
            r["first_error_native_outer"] == 8363
            and early["row"]["raw_sha256"] == "1391d67fa49e883d075db99705d9bba8b01e21bc91bd3e0a717f83abbf60788f"
        )
    else:
        assert not (out / "pressure/first-exclusion.json").exists()


@pytest.mark.skipif(
    not (V4 / "grant.json").is_file(), reason="Historical custody and native guest archives are in the primary checkout"
)
def test_real_signed_historical_approval_and_ordinary_cannot_start(tmp_path, monkeypatch):
    permit = json.loads((V4 / "grant.json").read_bytes())
    assert S["signed"](permit)["scope"] == "stage35-public-coarse-selector-three-short-only"
    spy = Mock(side_effect=AssertionError("No process can be started or signaled"))
    monkeypatch.setattr(subprocess, "Popen", spy)
    monkeypatch.setattr(S["guest"].__globals__["os"], "killpg", spy)
    (tmp_path / "short-pressure-grant.json").write_bytes((V4 / "grant.json").read_bytes())
    with pytest.raises(ValueError, match="does not authorize"):
        S["guest"](tmp_path, tmp_path / "out")
    ordinary = json.loads(
        (BASE / "stage35-followon-coordinator/fine-peak-live-20261129T1702Z/registration.json").read_bytes()
    )
    (tmp_path / "short-pressure-grant.json").write_text(json.dumps(ordinary))
    with pytest.raises(ValueError, match="signed short grant"):
        S["guest"](tmp_path, tmp_path / "out")
    forged = {**permit, "grant": {**permit["grant"], "scope": S["SCOPE"]}}
    with pytest.raises(ValueError, match="signature"):
        S["signed"](forged)
    spy.assert_not_called()
    assert not (tmp_path / "out").exists()


@pytest.mark.skipif(
    not FINE.is_file(), reason="Historical custody and native guest archives are in the primary checkout"
)
def test_registered_physical_scope_and_native_guest_hook():
    s = S
    history = s["read"](FINE, PIN)
    inputs = history["regular_input_files"]
    for name, h in s["FINE_INPUTS"].items():
        assert inputs[name.replace("case/", "peak/")] == h
    phase = BASE / "stage35-d133-pressure-acquisition/phase.py"
    assert s["original_phase"](phase, None)
    grant = {
        "scope": s["SCOPE"],
        "ordinary": False,
        "formal_arm": False,
        "allow_long": False,
        "provider_operations": False,
        "steps": 44,
        "fixed_window": [0, 43],
        "ranks": 368,
        "original_issue": s["SOURCE_ISSUE"],
        "checkpoint_scope": "original-warning-occurrence",
        "original_first_outer": 8339,
        "new_issue": "new",
        "native_argv": ["mpirun", "-np", "368", "SU2_CFD", "run.cfg"],
        "max_native_s": 420,
        "issued_epoch": time.time() - 2,
        "expires_epoch": time.time() + 30,
        "tolerance_pa": 250,
        "requested_pa": 100000,
        "sources": {
            p.name: s["sha"](p)
            for p in (ENTRY, HERE / "stage35_short_pressure.py", HERE / "stage35_pressure_observer.py")
        },
    }
    s["shape"](grant, time.time())
    for change in (
        {"scope": "ordinary"},
        {"allow_long": True},
        {"steps": 2501},
        {"steps": 12500},
        {"formal_arm": True},
        {"fixed_window": [1, 44]},
        {"scope": "comparative-201"},
        {"max_native_s": 421},
        {"requested_pa": 95000},
    ):
        with pytest.raises(ValueError):
            s["shape"]({**grant, **change}, time.time())


def test_pair_custody_same_occurrence_age_and_extents(tmp_path, monkeypatch):
    # The original donor outputs exist only as fingerprints; exercise byte acquisition on marked small files.
    f = S["entering"]
    ns = f.__globals__
    monkeypatch.setitem(ns, "FINE_SIZES", (5, 6))
    (tmp_path / "case").mkdir()
    fields = (b"rotor", b"stator")
    digests = [hashlib.sha256(x).hexdigest() for x in fields]
    files = {}
    for i, x in enumerate(fields):
        (tmp_path / "case" / f"initial_{i}.dat").write_bytes(x)
        files[f"restart_{i}.dat"] = {"bytes": len(x), "sha256": digests[i]}
    occ = {"issue_id": S["SOURCE_ISSUE"], "vm_uuid": "8848352c-35ee-4733-8239-778ce335b3d8", "boot_id": "boot"}
    old = tmp_path / "source-occurrence.json"
    old.write_text(json.dumps(occ))
    pair = tmp_path / "source-final-volumes.json"
    doc = {"issue_id": occ["issue_id"], "boot_id": "boot", "rows": 8339, "files": files}
    pair.write_text(json.dumps(doc))
    g = {
        "new_issue": "future",
        "original_issue": occ["issue_id"],
        "original_boot": "boot",
        "original_vm": occ["vm_uuid"],
        "source_final_volumes_sha256": S["sha"](pair),
        "source_occurrence_sha256": S["sha"](old),
    }
    p = {
        "input_sha256": {**S["FINE_INPUTS"], **{f"case/initial_{i}.dat": h for i, h in enumerate(digests)}},
        "first": {"consumed": {f"initial_{i}.dat": h for i, h in enumerate(digests)}},
    }
    assert f(tmp_path, g, p, {"issue_id": "future"})["files"]["rotor"]["sha256"] == digests[0]
    for bad in ({"rows": 8338}, {"issue_id": "another"}, {"boot_id": "another"}):
        pair.write_text(json.dumps({**doc, **bad}))
        with pytest.raises(ValueError):
            f(tmp_path, {**g, "source_final_volumes_sha256": S["sha"](pair)}, p, {"issue_id": "future"})
    pair.write_text(json.dumps(doc))
    (tmp_path / "case/initial_0.dat").write_bytes(b"wrong")
    with pytest.raises(ValueError):
        f(tmp_path, g, p, {"issue_id": "future"})
    (tmp_path / "case/initial_0.dat").unlink()
    with pytest.raises(ValueError):
        f(tmp_path, g, p, {"issue_id": "future"})


@pytest.mark.skipif(
    not (V4 / "grant.json").is_file(), reason="Historical custody and native guest archives are in the primary checkout"
)
def test_original_signed_envelope_with_guest_openssl():
    import base64

    env = json.loads((V4 / "grant.json").read_bytes())
    data = json.dumps(env["grant"], sort_keys=True, separators=(",", ":")).encode()
    sig = base64.b64decode(env["signature_base64"])
    S["verify_openssl"](data, sig)
    with pytest.raises(ValueError, match="signature"):
        S["verify_openssl"](data + b" ", sig)


def test_retain_complete_entering_fields(tmp_path, monkeypatch):
    retain = S["retain_fields"]
    monkeypatch.setitem(retain.__globals__, "FINE_SIZES", (5, 6))
    d = tmp_path / "returned"
    case = d / "case"
    case.mkdir(parents=True)
    occ = {"issue_id": "test-only-source", "boot_id": "test-only-boot", "vm_uuid": "test-only-VM"}
    (d / "occurrence.json").write_text(json.dumps(occ))
    fields = {}
    for i, value in enumerate((b"rotor", b"stator")):
        name = f"restart_{i}.dat"
        (case / name).write_bytes(value)
        fields[name] = {"sha256": S["sha"](case / name), "bytes": len(value)}
    q = d / "final-volumes.json"
    q.write_text(json.dumps({"rows": 8339, **occ, "files": fields}))
    dest = tmp_path / "retained"
    assert retain(d, S["sha"](q), S["sha"](d / "occurrence.json"), dest)[1]["ordinary_or_formal_credit"] is False
    (case / "restart_0.dat").write_bytes(b"wrong")
    assert (dest / "initial_0.dat").read_bytes() == b"rotor"
    with pytest.raises(ValueError, match="Changed native field"):
        retain(d, S["sha"](q), S["sha"](d / "occurrence.json"), tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


@pytest.mark.parametrize("early", [True, False])
@pytest.mark.skipif(
    not (BASE / "stage35-d133-pressure-acquisition/phase.py").is_file(),
    reason="Historical custody and native guest archives are in the primary checkout",
)
def test_pinned_original_guest_wait_loop_owns_real_child(tmp_path, monkeypatch, early):
    # Exact normal short guest logic, stand-ins only for physics, Linux paths and rank/hardware evidence.
    from shlex import quote
    from types import SimpleNamespace

    p = tmp_path / "guest"
    c = p / "case"
    c.mkdir(parents=True)
    rec = tmp_path / "receipt"
    rec.mkdir()
    data, window, issue, source = S["archived"]("fine-first-miss" if early else "healthy-complete")
    (p / "incoming").write_bytes(data)
    owner = S["Owned"](c, rec, S["config"](issue, window, source.get("input_sha256")), source, "closed-file-producer")
    native = BASE / "stage35-d133-pressure-acquisition/phase.py"
    fake = SimpleNamespace(sha=S["sha"], setup=lambda root, tools, env, *rest: env)
    monkeypatch.setitem(sys.modules, "rank_guard", fake)
    monkeypatch.setitem(
        sys.modules, "guest", SimpleNamespace(sample=lambda *a: {"sample": {}, "mpi_ranks": [], "cpu": {}})
    )
    monkeypatch.setitem(sys.modules, "probe", SimpleNamespace(CG=p))
    ns = {"__name__": "fixture_only", "__file__": str(native), "owned": owner}
    with monkeypatch.context() as mp:
        mp.setattr(sys, "path", sys.path.copy())
        exec(S["original_phase"](native, owner), ns)  # noqa: S102 - exact enrolled guest source

    def vpath(x):
        if str(x) == "/case":
            return p
        if str(x) == "/proc/sys/kernel/random/boot_id":
            return p / "boot"
        return Path(x)

    ns["Path"] = vpath
    ns["shutil"] = SimpleNamespace(which=lambda _: sys.executable)
    (p / "boot").write_text("fixture")
    (p / "memory.current").write_text("1")

    def put(name, document):
        (p / name).write_text(json.dumps(document))

    put(
        "phase-plan.json",
        {
            "steps": 44,
            "phase": "short",
            "input_sha256": {},
            "solver_sha256": S["sha"](Path(sys.executable)),
            "runtime_image": "fixture",
            "first": {},
            "binding": "fixture",
            "require_volumes": False,
            "pressure_pa": 100000,
        },
    )
    put("occurrence.json", {"issue_id": issue, "boot_id": "fixture", "physical_issue_sha256": "fixture"})
    put(
        "phase-permit.json",
        {
            "mode": "short",
            "issue_id": issue,
            "image": "fixture",
            "max_native_s": 3,
            "max_memory_bytes": 100,
            "latest_guest_finish_epoch": time.time() + 10,
            "phase_plan_sha256": S["sha"](p / "phase-plan.json"),
            "occurrence_sha256": S["sha"](p / "occurrence.json"),
        },
    )
    # The uninterpreted CFD binary is never executed. This foreground shell execs a byte writer.
    driver = """from pathlib import Path
import sys,time
p=Path("case");raw=Path("incoming").read_bytes().splitlines(keepends=True)
print("| 0 | 1.0",flush=True)
if sys.argv[1]=="early":
    (p/"run.csv").write_bytes(b"".join(raw[:28]));time.sleep(6)
else:
    (p/"run.csv").write_bytes(b"".join(raw));time.sleep(.55)
    for name in ["history_0.csv","history_1.csv"]: (p/name).write_bytes(b"".join(raw))
    for name in ["surface_flow_0.dat","surface_flow_1.dat"]: (p/name).write_bytes(b"fixture")
    print("| 43 | 1.0",flush=True)
"""
    (p / "producer").write_text(driver)
    (p / "Allrun").write_text(
        "exec " + quote(sys.executable) + " -IB producer " + ("early" if early else "complete") + "\n"
    )
    ns["go"]("short")
    code, result = owner.close(True)
    assert code == int(early) and result["sigterm_sent_to_owned_child"] is early
    assert (p / "native-receipt.json").exists() is (not early)
    assert result["first_error_native_outer"] == (8363 if early else None)


def test_independent_foreground_lifecycle_survives_early_exclusion(tmp_path):
    with subprocess.Popen([sys.executable, "-IB", "-c", "import time;time.sleep(4)"]) as independent:
        try:
            r = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(ENTRY),
                    "diagnostic",
                    "replay",
                    "fine-first-miss",
                    "--out",
                    str(tmp_path / "new"),
                ],
                check=False,
                capture_output=True,
                timeout=2,
            )
            assert (
                r.returncode == 1 and json.loads(r.stdout)["sigterm_sent_to_owned_child"] and independent.poll() is None
            )
        finally:
            independent.terminate()
            independent.wait(timeout=1)
