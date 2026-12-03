import csv
import hashlib
import io
import json
import struct
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_nearstall import paired as reader


def write(path, item):
    data = item if isinstance(item, bytes) else json.dumps(item, sort_keys=True).encode()
    path.write_bytes(data)
    return {"path": str(path), "sha256": hashlib.sha256(data).hexdigest()}


def field(points, value, zone):
    from stage35_thermal import BASE_FIELDS, GRID_VELOCITY

    names = BASE_FIELDS + (() if zone else GRID_VELOCITY)
    row = [0.0, 0.0, 0.0, 1.0, value, 0.0, 0.0, 220000.0, 1.0, 10.0] + ([] if zone else [0.0] * 3)
    return (
        struct.pack("<5i", 535532, len(names), points, 0, 0)
        + b"".join(n.encode().ljust(33, b"\0") for n in names)
        + struct.pack("<" + str(len(row)) + "d", *row) * points
    )


def evidence(n, failed, pressure, configured=20):
    indices = ["Time_Iter", "Outer_Iter", "Inner_Iter"]
    heads = [
        indices + ["MassFlowIn_1[1]", "MassFlowOut_1[1]", "MassFlowIn_2[1]", "MassFlowOut_2[1]", "PressureOut_2[1]"],
        indices + ["rms[Rho]", "rms[RhoU]", "rms[RhoV]", "rms[RhoW]", "rms[RhoE]", "rms[k]", "rms[w]"],
    ]

    def table(header, zone):
        f = io.StringIO()
        w = csv.writer(f)
        w.writerow(header)
        for j in range(n):
            w.writerow([0, j, 0] + ([1, 1, 1, 1, pressure] if zone is None else [-5 - zone - j / 100] * 7))
        return f.getvalue().encode()

    log = "".join(f"{x} grid points before partitioning.\n" for x in reader.POINTS)
    log += "Courant-Friedrichs-Lewy number: 10\n" * 2
    log += f"Maximum number of solver outer iterations: {configured}.\n"
    for i in (1, 0):
        log += f"Transferring using a mixing-plane interface from donor zone {i} to target zone {1 - i}.\n"
    log += "---- Begin Solver ----\n| Outer_Iter| rms[Rho][0]| rms[Rho][1]|\n"
    for j in (0, n - 1):
        log += f"| {j}| {-5 - j / 100:.6f}| {-6 - j / 100:.6f}|\n"
    if failed:
        log += 'MPI_ABORT was invoked on rank 39 in communicator MPI_COMM_WORLD\nwith errorcode 1.\nError in "void CSolver::SetResidual_RMS(const CGeometry*, const CConfig*)":\nSU2 has diverged (NaN detected).\n---- Error Exit ----\n'
    else:
        log += "--- Exit Success (SU2_CFD) ---\n"
    return [log.encode(), table(heads[0], None), table(heads[1], 0), table(heads[1], 1)]


def make_source(root, state, settings):
    high = state == "high"
    pressure = settings.get("high_pressure", 142686.411328125) if high else 100000.0
    d = root / state
    d.mkdir()
    argv = reader.ARGV if high and not settings.get("step") else reader.ARGV[:-1] + ["step.cfg"]
    pid = "source-" + state
    image = "su2@sha256:" + "c" * 64
    cfg = (
        "MESH_FILENAME= ../mesh.su2\nSOLUTION_FILENAME= initial.dat\nINLET_FILENAME= inlet_leak.dat\n"
        "KIND_TURB_MODEL= SST\nMULTIZONE= YES\nCONFIG_LIST= ( zone_1_warm.cfg, zone_2_warm.cfg )\nCFL_ADAPT= YES\n"
        f"RESTART_SOL= YES\nCFL_NUMBER= 10\nMARKER_GILES= ( outlet, STATIC_PRESSURE_1D, {pressure:.9g}, 0 )\nOUTER_ITER= 25\n"
    ).encode()
    if settings.get("ramped") and high:
        cfg += b"RAMP_OUTLET= YES\nRAMP_OUTLET_COEFF= (100000, 10, 300)\n"
    members = dict(zip(reader.CAPTURE, evidence(14 if high else 25, high, pressure, 25)))
    members.update(
        {
            "master.cfg": cfg,
            "rotor.cfg": b"GRID_MOVEMENT= ROTATING_FRAME\nMOTION_ORIGIN= 0 0 0\nROTATION_RATE= 0 0 1803.1171\nMACH_MOTION= 0.35\n",
            "stator.cfg": b"GRID_MOVEMENT= NONE\n",
        }
    )
    for i, n in enumerate(reader.POINTS):
        members[f"pair-{i}.bin"] = field(n, 2.0 + i + int(high), i)
    stamps = {}
    for n, b in members.items():
        stamps[n] = {"sha256": write(d / n, b)["sha256"], "bytes": len(b)}
    pair = [stamps[f"pair-{i}.bin"]["sha256"] for i in (0, 1)]
    inp = {f"initial_{i}.dat": v for i, v in enumerate(pair)}
    zones = {n: stamps[q]["sha256"] for n, q in zip(reader.ZONES, ("rotor.cfg", "stator.cfg"))}
    physical = {
        "machine": "stage-35",
        "simulation": "stageRans",
        "case": "public-load-probe",
        "slot": "1/public-load-probe",
        "boot_id": state + "-boot",
        "vm_uuid": state + "-vm",
        "issue_id": pid,
        "image": image,
    }
    phy = inp | {"mesh.su2": reader.MESH_SHA256, "inlet_leak.dat": reader.INLET, "inlet_leak_0.dat": reader.INLET}
    origin = physical | {
        "files": {"mesh.su2": reader.MESH_SHA256, "drive.py": reader.CAPTURE_DRIVER}
        | {"public-load-probe/" + k: v for k, v in phy.items() if k != "mesh.su2"},
        "first_native_decks": dict(zip(("rotor", "stator"), zones.values())),
    }
    op = write(d / "occurrence.json", origin)
    identity = physical | {
        "driver_sha256": reader.CAPTURE_DRIVER,
        "occurrence_sha256": op["sha256"],
        "elf_sha256": reader.STOCK,
        "mesh_sha256": reader.MESH_SHA256,
        "ranks": 368,
        "pair": pair,
        "classification": "public-native-diagnostic",
        "ordinary_credit": 0,
        "role": "registered-search" if high else "neighbor",
        "zone_decks": zones,
        "master_sha256": stamps["master.cfg"]["sha256"],
    }
    cap = {
        "schema": "stage35.public-native-capture/1",
        "issued": identity,
        "native_code": int(high),
        "diagnostic_exit": 86,
        "attempt": 0,
        "pair_kind": "exact-start",
        "zones": list(reader.ZONES),
        "argv": argv,
        "serial": 2,
        "origin": (
            {
                "kind": "one-successful-native-call",
                "hashes": pair,
                "argv": reader.ARGV[:-1] + ["step.cfg"],
                "serial": 1,
                "master_sha256": "1" * 64,
            }
            if high
            else {"kind": "issued-pair", "hashes": pair}
        ),
        "files": stamps,
        "native_error": stamps["log.su2"],
    }
    cp = write(d / "capture.json", cap)
    receipt = write(
        d / "receipt.json",
        {
            "schema": "stage35.public-capture-readback/1",
            "zero_ordinary_cases": True,
            "native_exit": int(high),
            "occurrence_sha256": op["sha256"],
            "packet_sha256": cp["sha256"],
        },
    )
    guard = identity | {
        "allowed": True,
        "expected": 368,
        "exported_ranks": "368",
        "mode": "ordinary",
        "argv": reader.ARGV[:-1] + ["step.cfg"],
        "first_input_fields": inp,
        "first_native_decks": origin["first_native_decks"],
    }
    rank = write(
        d / "rank-proof.json",
        {
            "independent_live_census": True,
            "guest": identity
            | {
                "packet_sha256": cp["sha256"],
                "first_guard": guard,
                "first_native": identity | {"initial_files_consumed": inp, "decks": origin["first_native_decks"]},
            },
        },
    )
    spec = {"pressure_pa": pressure, "receipt": receipt, "occurrence": op, "rank_proof": rank}
    return (
        spec,
        phy | zones | {"run.cfg": hashlib.sha256(cfg.replace(b"OUTER_ITER= 25", b"OUTER_ITER= 20")).hexdigest()},
        image,
    )


@pytest.fixture
def bundle(tmp_path, monkeypatch, request):
    # Authentic 2.54M / 1.95M row volumes are absent. Use two miniature grids only to exercise this file format.
    monkeypatch.setattr(reader, "POINTS", (3, 2))
    states = {}
    inputs = {}
    settings = getattr(request, "param", {})
    preceding = []
    for state in ("high", "healthy"):
        if settings.get("separate") and state == "high":
            from stage35_nearstall import split_source
            from stage35_nearstall.test_split_source import make_split

            _, states[state], inputs[state] = make_split(tmp_path / "split", monkeypatch)
            image = reader.read(Path(states[state]["producer_issue"]["path"]))["image"]
            preceding.extend({"case": "stage-35", k: v} for k, v in split_source.ledger_chain(states[state]))
        elif settings.get("ordinary"):
            states[state], allowed = ordinary(tmp_path, monkeypatch, state, peak_edition=(state == "healthy"))
            origin = reader.source(tmp_path, states[state], state, allowed)
            inputs[state], image = origin["inputs"], origin["source_image"]
            preceding.append({"case": "stage-35", "stage35_ordinary_source_issue_sha256": allowed[0]})
        else:
            states[state], inputs[state], image = make_source(tmp_path, state, settings)
    if not settings.get("ordinary"):
        monkeypatch.setattr(
            reader,
            "DIRECT_MASTERS",
            {
                "neighbor": hashlib.sha256((tmp_path / "healthy/master.cfg").read_bytes()).hexdigest(),
                "ramped": "1" * 64,
            },
        )
    receivers = "a" * 64
    profile = {
        "schema": "opengrid.stage35-nearstall-profile/1",
        "case": "stage-35",
        "mesh_sha256": reader.MESH_SHA256,
        "updates": 20,
        "ranks": 368,
        "max_seconds": 120,
        "programs": {"stock": reader.STOCK, "candidate": "b" * 64},
        "occurrences": {role: str(UUID(int=k + 1)) for k, role in enumerate(reader.ROLES)},
        "states": states,
        "independent_receiver_sha256": receivers,
    }
    pref = write(tmp_path / "profile.json", profile)
    enrollment = {"case": "stage-35", "stage35_nearstall_profile_sha256": pref["sha256"]}
    entrysha = hashlib.sha256(json.dumps(enrollment, separators=(",", ":"), sort_keys=True).encode()).hexdigest()

    def packet(fail=(), change=None, omit_seal=False):
        roles = {}
        for name in reader.ROLES:
            prog, state = name.split("_")
            d = tmp_path / name
            d.mkdir(exist_ok=True)
            common = {
                "calibration_entry_sha256": entrysha,
                "role": name,
                "occurrence_id": profile["occurrences"][name],
                "profile_sha256": pref["sha256"],
                "source_receipt_sha256": states[state]["receipt"]["sha256"],
                "argv": reader.ARGV,
                "ranks": 368,
                "updates": 20,
                "max_seconds": 120,
                "elf_sha256": profile["programs"][prog],
                "pressure_pa": states[state]["pressure_pa"],
                "cfl": [10, 10],
                "image": image,
                "boot_id": name + "boot",
                "vm_uuid": name + "vm",
            }
            outputs = reader.FILES + (reader.VOLUMES if state == "healthy" else ())
            issue = write(
                d / "issue.json",
                common
                | {
                    "schema": "opengrid.stage35-nearstall-issue/1",
                    "inputs_sha256": inputs[state],
                    "expected_empty_outputs": list(outputs),
                },
            )
            failed = (name == "stock_high") != (name in fail)
            data = dict(zip(reader.FILES, evidence(14 if failed else 20, failed, common["pressure_pa"])))
            if state == "healthy" and not failed:
                for z, n in enumerate(reader.VOLUMES):
                    data[n] = field(reader.POINTS[z], 3.0 + z, z)
                    data["log.su2"] += f"|SU2 binary restart                 |{n:<35}|\n".encode()
            ret = common | {
                "schema": "opengrid.stage35-nearstall-return/1",
                "issue_sha256": issue["sha256"],
                "independent_receiver_sha256": receivers,
                "loaded_inputs_sha256": inputs[state].copy(),
                "native_launches": 1,
                "retries": 0,
                "stop_reason": None,
                "native_seconds": 15.0,
                "native_exit_code": int(failed),
                "rank_elf_sha256": {str(i): common["elf_sha256"] for i in range(368)},
                "observed_fresh_outputs": list(data),
            }
            if change:
                change(name, data, ret)
            f = {k: write(d / k, x) for k, x in data.items()}
            ret["outputs_sha256"] = {k: x["sha256"] for k, x in f.items()}
            roles[name] = dict(issue=issue, files=f, **{"return": write(d / "return.json", ret)})
        c = write(
            tmp_path / "comparison.json",
            {"schema": "opengrid.stage35-nearstall-comparison/1", "roles": roles, "profile": pref},
        )
        rows = [*preceding, enrollment]
        if not omit_seal:
            rows.append(
                {
                    "case": "stage-35",
                    "source_profile_sha256": pref["sha256"],
                    "stage35_nearstall_comparison_sha256": c["sha256"],
                }
            )
        ledger = tmp_path / "ledger.yaml"
        ledger.write_text(yaml.safe_dump({"entries": rows}))
        return Path(c["path"]), c["sha256"], ledger

    return packet


def score(packet, *args, **kwargs):
    p, h, l = packet(*args, **kwargs)
    return reader.assess(p, h, ledger=l)


def test_scoped_pass_and_real_candidate_failure(bundle):
    c, v = score(bundle)
    assert c == 0 and v["passed"] and not v["ordinary_credit"] and set(v["native_output_sha256"]) == set(reader.ROLES)
    assert all(v["roles"][n][k] for n in reader.ROLES for k in ("issue_sha256", "return_sha256"))
    for role in ("candidate_high", "candidate_healthy"):
        c, v = score(bundle, [role])
        assert (
            c == 1
            and not v["passed"]
            and v["roles"][role]["first_residual_abort"]
            and len(v["native_output_sha256"]) == 4
        )
    assert score(bundle, ["stock_high"])[0] == 2
    assert score(bundle, ["stock_healthy"])[0] == 2


@pytest.mark.parametrize(
    "fault",
    [
        "rank",
        "retry",
        "initial",
        "zone",
        "first",
        "partial",
        "wrong_error",
        "long",
        "fresh",
        "deadline",
        "program",
        "inlet",
        "observed_window",
    ],
)
def test_corrupt_or_mismatched_native_is_unavailable(bundle, fault):
    def mutate(role, files, ret):
        if role != ("stock_high" if fault == "wrong_error" else "candidate_high"):
            return
        if fault == "rank":
            ret["rank_elf_sha256"].pop("367")
        elif fault == "retry":
            ret["retries"] = 1
        elif fault == "initial":
            ret["loaded_inputs_sha256"]["initial_0.dat"] = "2" * 64
        elif fault == "inlet":
            ret["loaded_inputs_sha256"]["inlet_leak_0.dat"] = "3" * 64
        elif fault == "zone":
            files["history_0.csv"], files["history_1.csv"] = files["history_1.csv"], files["history_0.csv"]
        elif fault == "observed_window":
            files["log.su2"] = files["log.su2"].replace(b"outer iterations: 20.", b"outer iterations: 8000.")
        elif fault == "first":
            files["log.su2"] = files["log.su2"].replace(b"-5.000000", b"-4.500000")
        elif fault == "partial":
            files["run.csv"] = b"\n".join(files["run.csv"].splitlines()[:-2]) + b"\n"
        elif fault == "wrong_error":
            files["log.su2"] = files["log.su2"].replace(b"CSolver::SetResidual_RMS", b"UnknownSystem::Killed")
        elif fault == "long":
            files["run.csv"] += files["run.csv"].splitlines()[-1] + b"\n"
        elif fault == "fresh":
            ret["observed_fresh_outputs"] = []
        elif fault == "deadline":
            ret["native_seconds"] = 121
        elif fault == "program":
            ret["elf_sha256"] = "b" * 63 + "c"

    with pytest.raises(ValueError):
        score(bundle, change=mutate)


def test_missing_provenance_cannot_claim_short_success(bundle, tmp_path):
    with pytest.raises(ValueError):
        score(bundle, omit_seal=True)
    path, h, l = bundle()
    (tmp_path / "high" / "pair-0.bin").write_bytes(b"missing full binary")
    with pytest.raises(ValueError):
        reader.assess(path, h, ledger=l)
    historic = HERE / "evidence.json"
    r = subprocess.run(
        [
            sys.executable,
            "-IB",
            str(HERE / "paired.py"),
            "--comparison",
            str(historic),
            "--comparison-sha256",
            reader.sha(historic),
        ],
        capture_output=True,
        check=False,
        text=True,
    )
    assert r.returncode == 2 and json.loads(r.stdout)["status"] == "unavailable"


@pytest.mark.parametrize("bundle", [{"high_pressure": 148117.5}, {"ramped": True}, {"step": True}], indirect=True)
def test_genuine_off_condition_abort_remains_diagnostic_only(bundle):
    code, data = score(bundle)
    assert code == 2 and data["status"] == "diagnostic_only" and not data["passed"]
    assert data["roles"]["stock_high"]["first_residual_abort"] and len(data["native_output_sha256"]) == 4


def test_actual_old_driver_pressures_and_trace_precision(bundle):
    _, data = score(bundle)
    assert data["historical_selected_pressure_pa"] == 142686.411328125
    assert data["applied_pressures_pa"] == [142686.411, 100000.0]
    assert data["archived_entering_pair_available"] is False and data["fresh_first_unramped_search_final"] is True


def ordinary(tmp_path, monkeypatch, state, cold=False, peak_edition=False):
    """Actual unmodified generated driver call chain; only MPI and external /proc samples are manufactured."""
    import os
    import runpy

    from stage35_nearstall import checkpoint_observer
    from stage35_thermal import BASE_FIELDS, GRID_VELOCITY

    from opencad.sim import su2
    from opencad.sim import su2_checkpoints as cp

    pressure = 142686.411328125 if state == "high" else 100000.0
    high = state == "high"
    name = "nearstall" if high else "peak"
    root = tmp_path / ("ordinary-" + state)
    root.mkdir()
    d = root / name
    d.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.syspath_prepend(str(root))
    elf = write(root / "SU2_CFD", b"manufactured executable identity")
    (root / "SU2_CFD").chmod(0o755)
    monkeypatch.setattr(reader, "STOCK", elf["sha256"])
    mesh = write(root / "mesh.su2", b"manufactured mesh")
    monkeypatch.setattr(reader, "MESH_SHA256", mesh["sha256"])
    monkeypatch.setattr(reader, "POINTS", (3, 2))
    zones = tuple(
        write(
            d / n,
            b"SPECIFIED_INLET_PROFILE= YES\nINLET_FILENAME= inlet_leak.dat\n"
            + f"% zone {z}\n".encode()
            + (b"% different peak RPM\n" if peak_edition and z == 0 else b""),
        )["sha256"]
        for z, n in enumerate(reader.ZONES)
    )
    if peak_edition:
        assert zones[1] == reader.ZONE_PINS[1]
        monkeypatch.setattr(reader, "PEAK_ROTOR", zones[0])
    else:
        monkeypatch.setattr(reader, "ZONE_PINS", zones)
    for n in ("inlet_leak.dat", "inlet_leak_0.dat"):
        inlet = write(d / n, b"manufactured peak injection" if peak_edition else b"manufactured injection table")
    monkeypatch.setattr(reader, "PEAK_INLET" if peak_edition else "INLET", inlet["sha256"])
    base = (
        "MESH_FILENAME= ../mesh.su2\nSOLUTION_FILENAME= initial.dat\nINLET_FILENAME= inlet_leak.dat\n"
        "KIND_TURB_MODEL= SST\nMULTIZONE= YES\nCONFIG_LIST= ( zone_1_warm.cfg, zone_2_warm.cfg )\nCFL_ADAPT= YES\n"
        f"RESTART_SOL= YES\nCFL_NUMBER= 10\nMARKER_GILES= ( outlet, STATIC_PRESSURE_1D, {pressure:.9g}, 0 )\nOUTER_ITER= 25\n"
    )
    for n in ("case.cfg", "warm.cfg"):
        (d / n).write_text(base)
    pair = []
    for z, n in enumerate(reader.POINTS):
        fields = BASE_FIELDS + (() if z else GRID_VELOCITY)
        row = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1000.0 if cold else 220000.0, 1.0, 10.0] + ([] if z else [0.0] * 3)
        f = struct.pack("<5i", 535532, len(fields), n, 0, 0) + b"".join(k.encode().ljust(33, b"\0") for k in fields)
        pair.append(write(d / f"initial_{z}.dat", f + struct.pack("<" + "d" * len(row), *row) * n)["sha256"])
    for tag, n, failed in (("search", 25, False), ("final", 14 if high else 25, high), ("retry", 25, False)):
        for file, data in zip(reader.FILES, evidence(n, failed, pressure, 25)):
            (d / (tag + "-" + file)).write_bytes(data)
    runner = root / "mpirun"
    runner.write_text(
        f"#!{sys.executable}\n"
        + """import sys,shutil
from pathlib import Path
d=Path.cwd(); cfg=sys.argv[-1]
search=cfg=="step.cfg"
tag="search" if search else ("retry" if (d/"first-final").exists() else "final")
if not search: (d/"first-final").touch()
for name in ("run.csv","history_0.csv","history_1.csv"):
    data=(d/(tag+"-"+name)).read_bytes()
    if search and name=="run.csv":
        step=len(list(d.glob("step*_0.dat")))
        if step<12: data=data.replace(b",1,1,1,1,",b",2,2,2,2,")
    (d/("step.csv" if search and name=="run.csv" else name)).write_bytes(data)
for z in (0,1): shutil.copyfile(d/f"initial_{z}.dat",d/f"restart_{z}.dat")
sys.stdout.buffer.write((d/(tag+"-log.su2")).read_bytes())
if tag=="final" and d.name=="nearstall": sys.exit(1)
"""
    )
    runner.chmod(0o755)
    monkeypatch.setenv("PATH", str(root) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("OPENCAD_RANKS", "368")
    mode = {"failed_final_from_step": 12} if high else {"completed_fixed_final": True}
    can = {
        "id": name,
        "dir": name,
        "key": "manufactured",
        "run": True,
        "same_mesh": True,
        "same_mesh_pressure": pressure,
        "tolerance": 0.002,
        "p_start": pressure,
        "dp": 0,
        "dp_hint": 0,
        "dp_max": 0,
        "max_steps": 13,
        "settle": 1,
        "step_iterations": 25,
        "ramp": 0,
        "first_order": 0,
        "fields": False,
        "final_corrections": 0,
        "row_scales": [1.0, 1.0],
        **({"target": 1.0} if high else {"p_out": pressure}),
    }
    opt = cp.options([{"case": name, "level": "1", "max_bytes": 250000, **mode}], "stage", [name], ["1"], 2)
    image = "su2@sha256:" + "c" * 64
    generated, pull = cp.stage(root, [can], opt, "1", image, lambda p: mesh["sha256"], su2.DRIVER)
    ident = can["stage_checkpoint"]
    assert name + "/stage-checkpoint-" + ident["occurrence"] + ".json" in pull
    cases = write(root / "cases.json", {"cases": [{k: v for k, v in can.items() if k not in ("id", "key")}]})
    started = write(d / "started.json", {"hash": "manufactured", "stage_checkpoint": ident})
    drv = write(root / "drive.py", generated.encode())
    prepared = {
        "cases.json": cases,
        "drive.py": drv,
        "started.json": started,
        "su2_checkpoints.py": {
            "path": str(root / "su2_checkpoints.py"),
            "sha256": reader.sha(root / "su2_checkpoints.py"),
        },
    }
    boot, vm = str(UUID(int=616)), str(UUID(int=1616))
    issue = {
        "schema": "stage35.ordinary-checkpoint-issue/1",
        "checkpoint_occurrence": ident["occurrence"],
        "issue_id": str(UUID(int=413 + int(high))),
        "case": name,
        "machine": "stage-35",
        "simulation": "stageRans",
        "level": "1",
        "key": "manufactured",
        "image": image,
        "ranks": 368,
        "pressure_pa": pressure,
        "mesh_sha256": mesh["sha256"],
        "elf_sha256": reader.STOCK,
        "boot_id": boot,
        "vm_uuid": vm,
        "prepared_sha256": {k: v["sha256"] for k, v in prepared.items()},
        "expected_final_sha256": hashlib.sha256(base.encode()).hexdigest(),
        "observer_sha256": reader.sha(Path(checkpoint_observer.__file__)),
        "entering_pair_sha256": pair,
    }
    issued = write(root / "independent-issue.json", issue)
    # Linux birth/boot and the two supervisor samples are a fixture. The generated guest
    # launches a real local stand-in, selects its real first final and performs its ordinary cleanup.
    monkeypatch.setitem(sys.modules, "su2_checkpoints", cp)
    monkeypatch.setattr(cp, "boot_id", lambda: boot)
    monkeypatch.setattr(cp, "process_birth", lambda pid: 4400)
    runpy.run_path(str(root / "drive.py"))
    handback = cp.report(d, ident, root / "archive")
    assert handback["status"] == "captured", handback
    packet = root / handback["path"]
    manifest = reader.read(packet / "manifest.json")
    a = manifest["invocation"]
    raw = {
        "mesh.su2": reader.MESH_SHA256,
        "run.cfg": a["master_sha256"],
        **a["zone_sha256"],
        **{f"initial_{z}.dat": x for z, x in enumerate(pair)},
        "inlet_leak.dat": inlet["sha256"],
        "inlet_leak_0.dat": inlet["sha256"],
    }
    samples = []
    for i in range(2):
        sample = {
            "schema": "stage35.ordinary-rank-sample/1",
            "observer_sha256": issue["observer_sha256"],
            "issue_sha256": issued["sha256"],
            "issue_id": issue["issue_id"],
            "case": name,
            "boot_id": boot,
            "vm_uuid": vm,
            "launcher_pid": a["launcher_pid"],
            "launcher_start_ticks": 4400,
            "argv": reader.ARGV,
            "begin_ns": a["launched_ns"] + i * 2,
            "end_ns": a["launched_ns"] + i * 2 + 1,
            "inputs_sha256": raw,
            "ranks": {str(j): [10000 + j, 5500, 200 + i, reader.STOCK] for j in range(368)},
        }
        samples.append(write(root / f"snapshot-{i}.json", sample))

    def ref(p):
        return {"path": str(p), "sha256": reader.sha(p)}

    spec = {
        "kind": "ordinary-checkpoint",
        "pressure_pa": pressure,
        "occurrence": issued,
        "prepared": prepared,
        "rank_samples": samples,
        "receipt": ref(packet / "manifest.json"),
        "guest_witness": ref(packet.with_suffix(".json")),
    }
    return spec, [issued["sha256"]]


@pytest.mark.parametrize("state", ["high", "healthy"])
def test_generated_ordinary_source_and_independent_rank_provenance(tmp_path, monkeypatch, state):
    item, authority = ordinary(tmp_path, monkeypatch, state)
    result = reader.source(tmp_path, item, state, authority)
    assert result["source_rows"] == ([14] * 3 if state == "high" else [25] * 3)
    assert result["thermal"][0]["minimum_K"] > 100.0
    with pytest.raises(ValueError):
        reader.source(tmp_path, item, state, [])
    sample = reader.read(Path(item["rank_samples"][1]["path"]))
    sample["ranks"].pop("367")
    item["rank_samples"][1] = write(tmp_path / "missing-rank.json", sample)
    with pytest.raises(ValueError, match="Rank observation"):
        reader.source(tmp_path, item, state, authority)
    sample["ranks"]["367"] = sample["ranks"]["366"]
    item["rank_samples"][1] = write(tmp_path / "reused-rank.json", sample)
    with pytest.raises(ValueError):
        reader.source(tmp_path, item, state, authority)


def test_generated_fixed_source_rejects_cold_start(tmp_path, monkeypatch):
    spec, enrolled = ordinary(tmp_path, monkeypatch, "healthy", cold=True)
    with pytest.raises(ValueError, match="Cold incoming"):
        reader.source(tmp_path, spec, "healthy", enrolled)


def test_earlier_checkpoint_writer_and_guest_must_match_together(tmp_path, monkeypatch):
    from opencad.sim import su2, su2_checkpoints
    from stage35_nearstall import ordinary_source

    # Manufacture an earlier recorder with identical executable behavior and distinct source bytes.
    staged = tmp_path / "earlier.py"
    staged.write_bytes(Path(su2_checkpoints.__file__).read_bytes() + b"\n# independent fixture edition\n")
    monkeypatch.setattr(su2_checkpoints, "__file__", str(staged))
    helper_sha = reader.sha(staged)
    driver_sha = hashlib.sha256(su2_checkpoints.instrument(su2.DRIVER).encode()).hexdigest()
    monkeypatch.setattr(ordinary_source, "PREVIOUS_WRITER_DRIVER", (helper_sha, driver_sha))
    spec, enrolled = ordinary(tmp_path, monkeypatch, "healthy")
    assert reader.source(tmp_path, spec, "healthy", enrolled)["source_rows"] == [25] * 3

    for pins in ((helper_sha, "0" * 64), ("0" * 64, driver_sha)):
        monkeypatch.setattr(ordinary_source, "PREVIOUS_WRITER_DRIVER", pins)
        with pytest.raises(ValueError, match="Unsupported checkpoint writer edition"):
            reader.source(tmp_path, spec, "healthy", enrolled)


@pytest.mark.parametrize("bundle", [{"ordinary": True}], indirect=True)
def test_two_ordinary_sources_and_four_real_reader_arms(bundle):
    import campaign_qualification as gate

    path, digest, ledger = bundle()
    result, data = reader.assess(path, digest, ledger=ledger)
    roles = reader.read(path)["roles"]
    gate.nearstall_sources({"profile_sha256": data["profile_sha256"]}, roles, data)
    assert gate.candidate_outputs("nearstall-first-final", {}, path.parent, data) == {
        k: v["files"]["log.su2"]["sha256"] for k, v in roles.items()
    }

    assert result == 0 and data["passed"] and set(data["source_thermal"]) == {"healthy", "high"}
    assert len(data["native_output_sha256"]) == 4 and not data["ordinary_credit"]
    assert data["source_boundary"]["healthy"] == "November peak rotor and leakage"


@pytest.mark.parametrize("bundle", [{"separate": True}], indirect=True)
def test_split_source_through_four_arm_campaign_reader(bundle):
    import campaign_qualification as gate

    path, digest_, ledger = bundle()
    code, result = reader.assess(path, digest_, ledger=ledger)
    assert code == 0 and result["passed"] and not result["ordinary_credit"]
    gate.nearstall_sources({"profile_sha256": result["profile_sha256"]}, reader.read(path)["roles"], result)


@pytest.mark.parametrize(
    ("master", "schema"),
    [
        ("run.cfg", None),
        ("run.cfg", "stage35.separate-stock-final-issue/1"),
        ("step.cfg", "stage35.stopped-search-issue/1"),
    ],
)
def test_external_observer_reads_proc_ancestry_and_actual_executable(tmp_path, monkeypatch, master, schema):
    from stage35_nearstall import checkpoint_observer as observer

    proc = tmp_path / "proc"
    case = tmp_path / "peak"
    case.mkdir()
    monkeypatch.setattr(observer, "PROC", proc)
    monkeypatch.setattr(observer, "RANKS", 2)
    monkeypatch.setattr(observer, "VM_UUID", tmp_path / "uuid")
    observer.VM_UUID.write_text(str(UUID(int=101)))
    boot = proc / "sys/kernel/random/boot_id"
    boot.parent.mkdir(parents=True)
    boot.write_text(str(UUID(int=103)))
    for n in (master, "initial_0.dat", "initial_1.dat", *reader.ZONES, "inlet_leak.dat", "inlet_leak_0.dat"):
        (case / n).write_text(n)
    (case.parent / "mesh.su2").write_text("mesh")
    elf = tmp_path / "native-elf"
    elf.write_bytes(b"manufactured native ELF")

    def process(pid, ppid, cmd, rank=None):
        d = proc / str(pid)
        d.mkdir(exist_ok=True)
        fields = ["S", str(ppid)] + ["0"] * 18
        fields[11], fields[12], fields[19] = "36", "7", str(pid + 100)
        (d / "stat").write_text(f"{pid} (process name ) here) " + " ".join(fields))
        (d / "cmdline").write_bytes(("\0".join(cmd) + "\0").encode())
        (d / "cwd").symlink_to(case) if not (d / "cwd").exists() else None
        if rank is not None:
            (d / "environ").write_bytes(f"OMPI_COMM_WORLD_RANK={rank}\0OMPI_COMM_WORLD_SIZE=2\0".encode())
            if not (d / "exe").exists():
                (d / "exe").symlink_to(elf)

    process(44, 1, ["mpirun", "-np", "2", "SU2_CFD", master])
    process(93, 44, ["daemon"])
    for rank in range(2):
        process(80 + rank, 93, ["/bin/SU2_CFD", master], rank)
    # Same numerical rank, case and ELF in a different launcher tree must be ignored.
    process(82, 1, ["/bin/SU2_CFD", master], 0)
    monkeypatch.setattr(observer.os, "sched_getaffinity", lambda pid: {0, 1}, raising=False)
    issued = write(tmp_path / "issue.json", {"issue_id": "authentic-owner-in-fixture", "schema": schema})
    measured = observer.snapshot(case, 44, Path(issued["path"]), issued["sha256"], master)
    assert measured.get("logical_cpus") == (2 if schema else None)
    assert measured["ranks"] == {str(k): [80 + k, 180 + k, 43, reader.sha(elf)] for k in range(2)}
    assert measured["launcher_start_ticks"] == 144 and measured["inputs_sha256"]["initial_1.dat"] == reader.sha(
        case / "initial_1.dat"
    )
    process(81, 1, ["/bin/SU2_CFD", master], 1)
    with pytest.raises(ValueError, match="missing ranks"):
        observer.snapshot(case, 44, Path(issued["path"]), issued["sha256"], master)


@pytest.mark.parametrize(("role", "exit_code"), [("stock_healthy", 2), ("candidate_healthy", 1)])
def test_finite_monitors_with_measured_cold_return(bundle, role, exit_code):
    def cold(name, files, ret):
        if name == role:
            fields = bytearray(files["restart_0.dat"])
            struct.pack_into("<d", fields, 20 + 33 * 13 + 8 * 7, 1000.0)
            files["restart_0.dat"] = bytes(fields)

    code, result = score(bundle, change=cold)
    assert code == exit_code and not result["passed"]
    assert result["roles"][role]["completed"] and not result["roles"][role]["thermal_passed"]
    assert result["roles"][role]["thermal"][0]["below_floor"] == 1
    delta = result["healthy_endpoint_minimum_change_K"]
    assert (delta[0] < 0 if role == "candidate_healthy" else delta[0] > 0) and delta[1] == 0


def test_successful_healthy_arm_needs_terminal_fields(bundle):
    def missing(name, files, _):
        if name == "candidate_healthy":
            del files["restart_1.dat"]

    with pytest.raises(ValueError, match="Missing or replaced native outputs"):
        score(bundle, change=missing)


def test_two_original_boundary_editions_and_crossed_inlets():
    high = reader.ZONE_PINS
    low = (reader.PEAK_ROTOR, high[1])
    assert reader.boundary_edition("healthy", low, [reader.PEAK_INLET] * 2).startswith("November peak")
    assert reader.boundary_edition("high", high, [reader.INLET] * 2).startswith("November near-stall")
    for state, zones, inlets in (
        ("healthy", high, [reader.PEAK_INLET] * 2),
        ("healthy", low, [reader.INLET] * 2),
        ("high", low, [reader.PEAK_INLET] * 2),
    ):
        with pytest.raises(ValueError, match="crossed"):
            reader.boundary_edition(state, zones, inlets)
