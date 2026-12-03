"""Manufactured native-byte checkpoints through each checkout's ordinary generated guest."""

import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from opencad.sim import su2
from opencad.sim import su2_checkpoints as cp

FIELDS = ["x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Turb_Kin_Energy", "Omega"]
GRID = ["Grid_Velocity_x", "Grid_Velocity_y", "Grid_Velocity_z"]
MASTER = """MULTIZONE= YES
WRT_ZONE_HIST= YES
SOLVER= RANS
KIND_TURB_MODEL= SST
MESH_FILENAME= ../mesh.su2
CONFIG_LIST= ( z0.cfg, z1.cfg )
SOLUTION_FILENAME= initial.dat
RESTART_SOL= YES
RESTART_FILENAME= restart.dat
OUTPUT_FILES= ( RESTART, SURFACE_TECPLOT_ASCII )
OUTPUT_WRT_FREQ= 4
OUTER_ITER= 4
CFL_NUMBER= 1
"""
CSV = '"Time_Iter","Outer_Iter","Inner_Iter"\n' + "".join(f"0,{j},0\n" for j in range(4))


def raw(zone, seed):
    names = FIELDS + ([] if zone else GRID)
    return (
        struct.pack("<5i", 535532, len(names), 2, 0, 0)
        + b"".join(n.encode().ljust(33, b"\0") for n in names)
        + struct.pack("<" + "d" * 2 * len(names), *(seed + i for i in range(2 * len(names))))
    )


def setup(tmp, monkeypatch, spec):
    monkeypatch.chdir(tmp)
    monkeypatch.syspath_prepend(str(tmp))
    (tmp / "mesh.su2").write_text("known manufactured mesh")
    c = tmp / "peak"
    c.mkdir()
    (c / "z0.cfg").write_text("GRID_MOVEMENT= ROTATING_FRAME\n")
    (c / "z1.cfg").write_text("GRID_MOVEMENT= NONE\n")
    for z in (0, 1):
        (c / f"initial_{z}.dat").write_bytes(raw(z, 0))
    (c / "case.cfg").write_text(MASTER)
    (tmp / "cases.json").write_text('{"cases":[]}')
    native = tmp / "SU2_CFD"
    native.write_text("file-only binary identity")
    native.chmod(0o755)
    fake = tmp / "mpirun"
    fake.write_text(
        f"#!{sys.executable}\n"
        + """import json,re,sys,shutil
from pathlib import Path
d=Path.cwd(); cfg=sys.argv[-1]; text=(d/cfg).read_text()
count=d/"calls"; i=1+int(count.read_text() if count.exists() else 0); count.write_text(str(i))
f=(d/"input-mode").read_text()
csv='"Time_Iter","Outer_Iter","Inner_Iter"\\n'+''.join(f'0,{j},0\\n' for j in range(4))
if (d/"monitors.csv").exists(): csv=(d/"monitors.csv").read_text()
if (d/"flow-slope").exists():
    q=float(re.search(r"outlet, STATIC_PRESSURE_1D, ([0-9.eE+-]+)",text).group(1)); m=1-1e-5*(q-100000)
    csv=csv.splitlines(keepends=True)[0]+''.join(f"0,{j},0,{m},{m},{m},{m}\\n" for j in range(4))
(d/(cfg[:-4]+".csv")).write_text(csv)
for z in (0,1): (d/f"history_{z}.csv").write_text(csv)
if cfg=="start.cfg":
    if f=="cold-retry" and i==1:
        sys.exit(12)
    for z in (0,1):
        if f=="cold-stale" and z==1: print("|SU2 binary restart                 |restart_1.dat                      |"); continue
        dst=d/f"restart_{z}.dat"
        content=(d/f"made-{z}.bin").read_bytes()
        dst.write_bytes(content[:-1] if f=="cold-partial" and z==1 else content)
        print(f"|SU2 binary restart                 |{dst.name:<35}|")
    sys.exit(0)
if cfg=="run.cfg" and f=="cold-normal":
    for z in (0,1): shutil.copyfile(d/f"last-{z}.bin",d/f"restart_{z}.dat")
if cfg=="step.cfg":
    for z in (0,1): shutil.copyfile(d/f"made-{z}.bin",d/f"restart_{z}.dat")
    sys.exit(0)
if "WRT_RESTART_OVERWRITE= NO" in text:
    for z in (0,1):
        for j in (2,3):
            dest=d/f"restart_{z}_{j:06d}.dat"
            shutil.copyfile(d/f"{'made' if j==2 else 'last'}-{z}.bin",dest)
            print(f"|SU2 binary restart + iter          |{dest.name:<35}|")
        shutil.copyfile(d/f"last-{z}.bin",d/f"restart_{z}.dat")
elif f=="fail" and not (d/"first-failed").exists():
    (d/"first-failed").touch()
    print("manufactured failed native call")
    sys.exit(12)
"""
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp) + os.pathsep + os.environ["PATH"])
    (c / "input-mode").write_text("fail" if "failed_final_from_step" in spec else "ok")
    for z in (0, 1):
        (c / f"made-{z}.bin").write_bytes(raw(z, 10))
        (c / f"last-{z}.bin").write_bytes(raw(z, 18))
    full = {"case": "peak", "level": "1", "max_bytes": 50000, **spec}
    options = cp.options([full], "stage", ["peak"], ["1"], 2)
    cases = [{"id": "peak", "key": "casekey", "dir": "peak", "run": True, "target": 1}]
    rendered, pull = cp.stage(
        tmp, cases, options, "1", "pinned-image", lambda path: cp.info(path)["sha256"], su2.DRIVER
    )
    request = cases[0]["stage_checkpoint"]
    assert pull == [
        f"peak/stage-checkpoint-{request['occurrence']}/*",
        f"peak/stage-checkpoint-{request['occurrence']}.json",
    ]
    (c / "started.json").write_text(json.dumps({"hash": "casekey", "stage_checkpoint": request}))
    ns = {}
    exec(compile(rendered, "drive.py", "exec"), ns)  # noqa: S102 -- generated project guest under test
    ns.update(
        c=cases[0],
        d="peak",
        guard_search=False,
        checkpoint=cp.Recorder("peak", request),
        start=(100000, "step12"),
        k=12,
    )
    return c, ns, request


@pytest.mark.parametrize("request_spec", [{"final_outer": 2}, {"failed_final_from_step": 12}])
def test_full_pair_before_ordinary_retry_or_cleanup(tmp_path, monkeypatch, request_spec):
    c, ns, spec = setup(tmp_path, monkeypatch, request_spec)
    if "failed_final_from_step" in spec:
        assert ns["solve"]("peak", MASTER, "step.cfg")[0] == 0
        assert ns["carry"]("peak", "restart", "peak", "step12")
        ns["checkpoint"].remember(12, {"p": 100000, "code": 0, "stalled": False})
        assert ns["carry"]("peak", "step12", "peak", "initial")
    assert ns["solve"]("peak", MASTER, "run.cfg") == ((0, 1) if "failed_final_from_step" in spec else (0, 0))
    rep = cp.report(c, spec)
    assert rep["status"] == "captured"
    result = cp.verify(c / rep["path"], rep["manifest_sha256"])
    packet = c / rep["path"]
    assert all((packet / f"zone-{z}.bin").read_bytes() == raw(z, 10) for z in (0, 1))
    if "failed_final_from_step" in spec:
        assert result["invocation"]["native_exit"] == 12
        assert "manufactured failed" in (packet / "log.su2").read_text()
        assert result["invocation"]["search_step"]["index"] == 12
        assert (c / "run.cfg").read_text() != (packet / "run.cfg").read_text()
        for old in c.glob("step12_*.dat"):
            old.unlink()
    else:
        assert result["invocation"]["native_exit"] == 0 and result["invocation"]["rows"] == 3
        assert (packet / "history-prefix.csv").read_text() == "".join(CSV.splitlines(keepends=True)[:4])
        assert not list(c.glob("restart_[01]_*.dat"))
        assert all((c / f"restart_{z}.dat").read_bytes() == raw(z, 18) for z in (0, 1))
    (packet / "zone-0.bin").write_bytes(raw(0, 11))
    assert cp.report(c, spec)["status"] == "unverified"


def test_no_policy_and_missing_or_wrong_donor(tmp_path, monkeypatch):
    assert cp.options(None, "cascade", [], [], 0) == {}
    assert cp.stage(
        tmp_path, [{"id": "peak", "dir": "peak", "key": "k", "run": False}], {}, "1", "image", None, su2.DRIVER
    ) == (su2.DRIVER, [])
    c, ns, spec = setup(tmp_path, monkeypatch, {"failed_final_from_step": 12})
    ns["start"] = (99000, "step11")
    ns["solve"]("peak", MASTER, "run.cfg")
    rep = cp.report(c, spec)
    assert rep["status"] == "different_search_donor" and not list((c / rep["path"]).glob("*.bin"))
    with pytest.raises(ValueError):
        cp.verify(c / rep["path"], rep["manifest_sha256"])


@pytest.mark.parametrize(
    "spec",
    [
        {"final_outer": 2, "failed_final_from_step": 1},
        {"final_outer": True},
        {"final_outer": 0},
        {"final_outer": 2, "level": "missing"},
    ],
)
def test_request_scope_or_invalid_index(spec):
    base = {"case": "peak", "level": "1", "max_bytes": 50000, **spec}
    with pytest.raises(ValueError):
        cp.options([base], "stage", ["peak"], ["1"], 2)
    with pytest.raises(ValueError):
        cp.options([base], "rotor", ["peak"], ["1"], 1)


def test_stale_suffix_and_controller_bound(tmp_path, monkeypatch):
    c, ns, _spec = setup(tmp_path, monkeypatch, {"final_outer": 2})
    (c / "restart_0_000002.dat").write_bytes(raw(0, 99))
    with pytest.raises(ValueError, match="collide"):
        ns["solve"]("peak", MASTER, "run.cfg")
    assert not (c / "calls").exists()
    with pytest.raises(ValueError):
        cp.number_deck(MASTER, 1)
    with pytest.raises(ValueError):
        cp.number_deck(MASTER, 3)


def test_completed_guest_case_captures_before_retry_and_cleanup(tmp_path, monkeypatch):
    # the passage passes 1.0 kg/s at 100 kPa, 0.01 kg/s less per kPa above: the search brackets 0.995 kg/s between its
    # first two steps and lands on it at its third, the donor of the first final
    c, _, spec = setup(tmp_path, monkeypatch, {"failed_final_from_step": 2})
    outlet = "MARKER_GILES= ( inlet, TOTAL_CONDITIONS_PT, 1e5, 288, 1, 0, 0, 1, 0, outlet, STATIC_PRESSURE_1D, 100000, 0.0, 0, 0, 0, 1, 0 )\n"
    (c / "case.cfg").write_text(MASTER + outlet)
    (c / "warm.cfg").write_text(MASTER + outlet)
    (c / "flow-slope").touch()
    q = '"Time_Iter","Outer_Iter","Inner_Iter","MassFlowIn_1","MassFlowOut_1","MassFlowIn_2","MassFlowOut_2"\n'
    (c / "monitors.csv").write_text(q)
    rec = {
        "dir": "peak",
        "run": True,
        "target": 0.995,
        "tolerance": 0.002,
        "p_start": 100000,
        "dp": 1000,
        "dp_hint": 500,
        "dp_max": 2000,
        "max_steps": 3,
        "settle": 1,
        "step_iterations": 4,
        "ramp": 0,
        "first_order": 0,
        "fields": False,
        "final_corrections": 0,
        "row_scales": [1.0, 1.0],
        "stage_checkpoint": spec,
    }
    (tmp_path / "cases.json").write_text(json.dumps({"cases": [rec]}))
    exec(compile(cp.instrument(su2.DRIVER), "drive.py", "exec"), {})  # noqa: S102 -- generated project guest under test
    done = json.loads((c / "done.json").read_text())
    assert done["code"] == 0 and done["retries"] == 1 and [s["p"] for s in done["steps"]] == [100000, 101000, 100500]
    assert done["outlet_pressure"] == 100500
    assert not list(c.glob("step[0-9]*_*.dat"))
    archive = tmp_path / "permanent"
    out = cp.report(c, spec, archive)
    assert out["status"] == "captured" and not (c / Path(out["path"]).name).exists()
    assert cp.report(c, spec, archive) == out
    packet = archive.parent / out["path"]
    record = cp.verify(packet, out["manifest_sha256"])
    assert record["invocation"]["native_exit"] == 12
    assert record["invocation"]["search_step"]["measurement"] == done["steps"][2]
    assert (packet / "source-step.cfg").is_file() and (packet / "zone-0.bin").read_bytes() == raw(0, 10)


def test_actual_study_cli_accepts_checkpoint_request_file(tmp_path):
    from types import SimpleNamespace

    from opencad.schemas import Simulation
    from opencad.sim.cli import simulation

    original = Simulation(
        id="s", solver="su2", physics="cfd_compressible", cases=["peak"], settings={"passage": "stage"}
    )
    requested = [{"case": "peak", "level": "0.64", "max_bytes": 1700000000, "final_outer": 8338}]
    path = tmp_path / "registered.json"
    path.write_text(json.dumps(requested))
    result = simulation(
        SimpleNamespace(simulations=[original]), "s", "peak", levels="[0.64]", sets=[f"stage_checkpoints={path}"]
    )
    assert cp.options(
        result.settings["stage_checkpoints"],
        result.settings["passage"],
        result.cases,
        [lv.label for lv in result.levels()],
        2,
    ) == {("peak", "0.64"): requested[0]}


COLD = MASTER.replace("RESTART_SOL= YES", "RESTART_SOL= NO") + "MUSCL_FLOW= YES\n"
COLD_SPEC = {
    cp.COLD_ROWS: {
        "mesh_sha256": hashlib.sha256(b"known manufactured mesh").hexdigest(),
        "zones": {"0": [1, 0], "1": [1]},
    }
}


def test_cold_named_rows_survive_ordinary_warm_write_and_cleanup(tmp_path, monkeypatch):
    c, _, spec = setup(tmp_path, monkeypatch, COLD_SPEC)
    (c / "input-mode").write_text("cold-normal")
    (c / "case.cfg").write_text(COLD)
    (c / "warm.cfg").write_text(MASTER)
    (tmp_path / "cases.json").write_text(
        json.dumps(
            {"cases": [{"dir": "peak", "run": True, "first_order": 4, "fields": False, "stage_checkpoint": spec}]}
        )
    )
    exec(compile(cp.instrument(su2.DRIVER), "drive.py", "exec"), {})  # noqa: S102
    assert json.loads((c / "done.json").read_text())["code"] == 0
    assert not list(c.glob("first_*.dat"))
    assert (c / "restart_0.dat").read_bytes() == raw(0, 18)
    result = cp.report(c, spec, tmp_path / "archive")
    assert result["status"] == "captured"
    dest = tmp_path / result["path"]
    v = cp.verify(dest, result["manifest_sha256"])
    assert v["invocation"]["phase"] == "start.cfg" and set(v["invocation"]["histories"]) == {
        "start.csv",
        "history_0.csv",
        "history_1.csv",
    }
    assert all(h["rows"] == 4 for h in v["invocation"]["histories"].values())
    assert not list(dest.glob("*.dat")) and not list(dest.glob("*.bin"))
    assert v["samples"]["0"]["1"]["x"] == 23.0 and v["samples"]["1"]["1"]["Energy"] == 27.0
    assert (dest / "zone-0.rows").read_bytes() == raw(0, 10)[-104:] + raw(0, 10)[-208:-104]
    assert (dest / "zone-1.rows").read_bytes() == raw(1, 10)[-80:]
    cli = subprocess.run(
        [sys.executable, "-B", "-m", "opencad.sim.su2_checkpoints", str(dest), "--sha256", result["manifest_sha256"]],
        env={**os.environ, "PYTHONPATH": str(Path(cp.__file__).resolve().parents[2])},
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(cli.stdout)["samples"] == v["samples"]
    (dest / "zone-1.rows").write_bytes(raw(1, 18)[-80:])
    with pytest.raises(ValueError):
        cp.verify(dest, result["manifest_sha256"])


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("cold-retry", "cold_start_failed"),
        ("cold-stale", "unverified"),
        ("cold-short", "unverified"),
        ("cold-partial", "unverified"),
    ],
)
def test_cold_first_invocation_refuses_wrong_endpoint(tmp_path, monkeypatch, mode, expected):
    c, ns, spec = setup(tmp_path, monkeypatch, COLD_SPEC)
    (c / "input-mode").write_text(mode)
    (c / "restart_1.dat").write_bytes(raw(1, 99))
    if mode == "cold-short":
        (c / "monitors.csv").write_text("".join(CSV.splitlines(keepends=True)[:-1]))
    # Inspect the capture at the native return. Some driver editions also reject a partial pair during carry().
    ns["solve"]("peak", COLD.replace("MUSCL_FLOW= YES", "MUSCL_FLOW= NO"), "start.cfg")
    out = cp.report(c, spec)
    assert out["status"] == expected
    a = cp.read_json(c / out["path"] / "manifest.json")["invocation"]
    assert a["phase"] == "start.cfg" and a["attempt"] == 0
    if mode == "cold-retry":
        assert a["native_exit"] == 12 and int((c / "calls").read_text()) == 2
    assert not list((c / out["path"]).glob("*.rows"))


def test_suppressed_cold_start_and_unbound_mesh(tmp_path, monkeypatch):
    c, ns, spec = setup(tmp_path, monkeypatch, COLD_SPEC)
    ns["solve"]("peak", MASTER, "run.cfg")
    assert cp.report(c, spec)["status"] == "cold_start_not_run"
    args = {"case": "peak", "level": "1", "max_bytes": 50000, **COLD_SPEC}
    for zones in ({"0": [1, 1]}, {"2": [1]}, {"0": [True]}, {"1": [-1]}, {}):
        with pytest.raises(ValueError):
            cp.options(
                [{**args, cp.COLD_ROWS: {**COLD_SPEC[cp.COLD_ROWS], "zones": zones}}], "stage", ["peak"], ["1"], 2
            )
    opts = cp.options([args], "stage", ["peak"], ["1"], 2)
    with pytest.raises(ValueError, match="different mesh"):
        cp.stage(
            tmp_path,
            [{"id": "peak", "run": True, "dir": "peak", "key": "k"}],
            opts,
            "1",
            "image",
            lambda path: "a" * 64,
            su2.DRIVER,
        )


def test_cold_missing_write_wrong_zone_or_gid(tmp_path):
    from io import BytesIO

    once = b"|SU2 binary restart                 |restart_0.dat                      |\n"
    for text in (once, once + once + once.replace(b"_0", b"_1")):
        with pytest.raises(ValueError):
            cp.pair_writes(BytesIO(text))
    p = tmp_path / "restart_1.dat"
    p.write_bytes(raw(0, 43))
    with pytest.raises(ValueError):
        cp.cold_volume(p, 1, [0])
    with pytest.raises(ValueError):
        cp.cold_volume(p, 0, [2])


@pytest.mark.parametrize("damage", [None, "zone-history", "byte-limit", "unreached", "missing-mesh"])
def test_successful_producer_survives_numerical_boundary_without_final(tmp_path, monkeypatch, damage):
    # Manufacture a genuine success at the first pressure and a numerical failure 50 Pa above.
    index = 9 if damage == "unreached" else 0
    request = {cp.SEARCH_STEP: index, "max_bytes": 500 if damage == "byte-limit" else 50000}
    c, _, spec = setup(tmp_path, monkeypatch, request)
    master = MASTER + "MARKER_GILES= ( outlet, STATIC_PRESSURE_1D, 100000 )\n"
    (c / "case.cfg").write_text(master)
    (c / "warm.cfg").write_text(master)
    if damage == "missing-mesh":
        (tmp_path / "mesh.su2").unlink()
    q = '"Time_Iter","Outer_Iter","Inner_Iter","MassFlowIn_1","MassFlowOut_1","MassFlowIn_2","MassFlowOut_2"\n'
    (c / "monitors.csv").write_text(q + "".join(f"0,{i},0,1,1,1,1\n" for i in range(4)))
    fake = tmp_path / "mpirun"
    native = fake.read_text().replace(
        'if cfg=="step.cfg":',
        """if cfg=="run.cfg": raise SystemExit("unexpected final")
if cfg=="step.cfg":
    print("native short producer",i)
    if "STATIC_PRESSURE_1D, 100050" in text: sys.exit(12)
    for z in (0,1):
        head='"Time_Iter","Outer_Iter","Inner_Iter","zone'+str(z)+'"'
        (d/f"history_{z}.csv").write_text(head+chr(10)+''.join(f'0,{r},0,{z+1}'+chr(10) for r in range(4)))""",
    )
    if damage == "zone-history":
        native = native.replace("for r in range(4)", "for r in range(4-z)")
    fake.write_text(native)
    rec = {
        "id": "peak",
        "dir": "peak",
        "key": "casekey",
        "run": True,
        "target": 0.5,
        "tolerance": 0.002,
        "p_start": 100000,
        "dp": 50,
        "dp_hint": 50,
        "dp_max": 50,
        "max_steps": 3,
        "settle": 1,
        "step_iterations": 4,
        "ramp": 0,
        "first_order": 0,
        "fields": False,
        "final_corrections": 0,
        "row_scales": [1.0, 1.0],
        "stage_checkpoint": spec,
    }
    (tmp_path / "cases.json").write_text(json.dumps({"cases": [rec]}))
    exec(compile(cp.instrument(su2.DRIVER), "drive.py", "exec"), {})  # noqa: S102
    done = cp.read_json(c / "done.json")
    search = cp.read_json(c / "search.json")
    assert done["code"] == 5 and search["reason"] == "target_beyond_numerical_boundary"
    assert len(search["steps"]) == 2 and not (c / "run.cfg").exists()
    assert int((c / "calls").read_text()) == 4
    recovery = c / search["restart_manifest"]["path"]
    archive = tmp_path / "permanent"
    result = cp.report(c, spec, archive)
    if damage:
        assert result["status"] == "unverified"
        return
    assert result["status"] == "captured"
    packet = tmp_path / result["path"]
    got = cp.verify(packet, result["manifest_sha256"])
    assert cp.verify_search_recovery(got, recovery, search["restart_manifest"]["sha256"]) == index
    assert got["invocation"]["measurement"] == search["steps"][0]
    assert got["invocation"]["native_exit"] == 0 and got["invocation"]["attempt"] == 0
    assert got["invocation"]["launcher_pid"] > 0 and got["invocation"]["arguments"][-1] == "step.cfg"
    assert (packet / "log.su2").read_text().strip() == "native short producer 1"
    assert (packet / "step.csv").read_bytes() == (c / "monitors.csv").read_bytes()
    for z in (0, 1):
        assert f'"zone{z}"' in (packet / f"history_{z}.csv").read_text()
    assert not list(packet.glob("*.bin"))
    assert cp.report(c, spec, archive) == result
    (recovery.parent / "restart_1.dat").write_bytes(raw(1, 99))
    with pytest.raises(ValueError, match="fields"):
        cp.verify_search_recovery(got, recovery, search["restart_manifest"]["sha256"])
    (packet / "log.su2").write_text("different native attempt")
    assert cp.report(c, spec, archive)["status"] == "unverified"


@pytest.mark.parametrize("index", [6, 12])
def test_completed_search_step_uses_last_native_pressure_pass(tmp_path, monkeypatch, index):
    c, ns, spec = setup(tmp_path, monkeypatch, {cp.SEARCH_STEP: index})
    ns["k"] = index
    deck = MASTER + "MARKER_GILES= ( outlet, STATIC_PRESSURE_1D, 100000 )\n"
    fake = tmp_path / "mpirun"
    fake.write_text(
        fake.read_text().replace(
            'if cfg=="step.cfg":',
            """if cfg=="step.cfg":
    print("native call",i)
    if i==2: sys.exit(12)""",
        )
    )
    assert ns["solve"]("peak", deck, "step.cfg") == (0, 0)
    assert ns["solve"]("peak", deck, "step.cfg") == (0, 1)
    assert ns["carry"]("peak", "restart", "peak", f"step{index}")
    row = {"p": 100000, "code": 0, "stalled": False, "settled": True, "passes": 2}
    ns["checkpoint"].remember(index, row)
    result = cp.report(c, spec)
    assert result["status"] == "captured"
    packet = c / result["path"]
    meta = cp.verify(packet, result["manifest_sha256"])["invocation"]
    assert meta["measurement"] == row and meta["attempt"] == 1 and meta["index"] == index
    assert (packet / "log.su2").read_text().strip() == "native call 3"
    assert float(cp.setting((packet / "step.cfg").read_text(), "CFL_NUMBER")) == 0.5
    assert not (packet / "run.cfg").exists()


@pytest.mark.parametrize("failed_correction", [False, True])
def test_failed_warm_final_preserves_actual_pair_only_on_failure(tmp_path, monkeypatch, failed_correction):
    import inspect

    c, ns, spec = setup(tmp_path, monkeypatch, {"failed_warm_final": True})
    (c / "warm.cfg").write_text(MASTER)
    csv = '"Time_Iter","Outer_Iter","Inner_Iter","MassFlowIn_1","MassFlowOut_1","MassFlowIn_2","MassFlowOut_2"\n'
    (c / "monitors.csv").write_text(csv + "".join(f"0,{i},0,1,1,1,1\n" for i in range(4)))
    (c / "input-mode").write_text("cold-normal")
    if not failed_correction:
        # Exercise the generated case-complete hook and normal host archive.
        case = {
            "dir": "peak",
            "run": True,
            "same_mesh": True,
            "row_scales": [1.0, 1.0],
            "p_out": 100000,
            "stage_checkpoint": spec,
        }
        (tmp_path / "cases.json").write_text(json.dumps({"cases": [case]}))
        exec(compile(cp.instrument(su2.DRIVER, failed_warm=True), "drive.py", "exec"), {})  # noqa: S102
        assert json.loads((c / "done.json").read_text())["code"] == 0
        receipt = cp.report(c, spec, tmp_path / "kept")
        packet = tmp_path / receipt["path"]
        assert receipt["status"] == "no_failed_warm_final"
        assert json.loads((packet / "manifest.json").read_text())["invocation"]["warm_launches"] == 1
        assert {p.name for p in packet.iterdir()} == {"manifest.json"}
        return

    assert ns["solve"]("peak", MASTER, "run.cfg") == (0, 0)
    assert all((c / f"restart_{z}.dat").read_bytes() == raw(z, 18) for z in (0, 1))
    assert not (c / ("stage-checkpoint-" + spec["occurrence"])).exists()
    (c / "input-mode").write_text("fail")
    correction = ns["try_correction"]
    extra = {"stop": None, "terminal_identity": None} if "stop" in inspect.signature(correction).parameters else {}
    trial = correction("peak", (1, [1, 1], None), 1, 1, MASTER, **extra)
    assert not trial["accepted"] and trial["code"] == 0 and trial["retries"] == 1
    ns["checkpoint"].finished()
    assert all((c / f"initial_{z}.dat").read_bytes() == raw(z, 0) for z in (0, 1))

    # Exercise the Azure downloader itself, replacing only the SSH endpoint with a local fixture.
    from opencad.sim import remote

    guest = tmp_path / "issued"
    guest.mkdir()
    c.rename(guest / c.name)
    host = tmp_path / "download"
    host.mkdir()
    spec_base = f"peak/stage-checkpoint-{spec['occurrence']}"

    def local_rsync(command, *, timeout):
        assert command[-2] == f"{remote.USER}@offline:/issued/"
        subprocess.run([*command[:-2], str(guest) + "/", command[-1]], timeout=timeout, check=True)
        return ""

    monkeypatch.setattr(remote, "_command", local_rsync)
    monkeypatch.setattr(remote, "_ssh_args", lambda: ["ssh"])
    remote._rsync(
        "offline",
        host,
        "/issued",
        pull=True,
        include=[*su2.PULL, spec_base + "/*", spec_base + ".json"],
        exclude=su2.PULL_EXCLUDE,
    )
    assert not list((host / "peak").glob("initial*.dat"))
    receipt = cp.report(host / "peak", spec, host / "permanent")
    assert receipt["status"] == "captured", receipt
    packet = host / receipt["path"]
    a = cp.verify(packet, receipt["manifest_sha256"])["invocation"]
    assert a["native_exit"] == 12 and a["attempt"] == 0 and a["launched_ns"] < a["returned_ns"]
    diag = host / "peak" / a["failure_diagnostic"]["path"]
    assert cp.info(diag)["sha256"] == a["failure_diagnostic"]["sha256"]
    assert all((packet / f"zone-{z}.bin").read_bytes() == raw(z, 18) for z in (0, 1))


def test_failed_warm_budget_and_requested_stop(tmp_path, monkeypatch):
    c, ns, spec = setup(tmp_path, monkeypatch, {"failed_warm_final": True, "max_bytes": 1200})
    recorder = ns["checkpoint"]
    (c / "run.cfg").write_text(MASTER)
    recorder.before("run.cfg", 0, 1, None)
    recorder.launched(os.getpid())
    recorder.after("run.cfg", -15, stopped=3)
    assert not recorder.seen and not recorder.dest.exists()
    (c / "input-mode").write_text("fail")
    assert ns["solve"]("peak", MASTER, "run.cfg") == (0, 1)
    report = cp.report(c, spec)
    assert report["status"] == "unverified"
    packet = c / report["path"]
    assert list(packet.iterdir()) == [packet / "manifest.json"]
    attempt = json.loads((packet / "manifest.json").read_text())["invocation"]
    assert attempt["native_exit"] == 12 and "budget" in attempt["reason"]
