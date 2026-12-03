"""File-only controls for the fine-peak pressure repeat. Fabricated custody never receives scientific credit."""

import gzip
import hashlib
import json
import runpy
from pathlib import Path

import pytest

D = Path(__file__).resolve().parent
A = runpy.run_path(str(D / "stage35_pressure_repeat.py"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, packet):
    raw = json.dumps(packet, sort_keys=True).encode()
    path.write_bytes(raw)
    return digest(raw)


def real_coarse():
    raw = gzip.decompress((D / "public-stage35-pressure-control.csv.gz").read_bytes())
    metadata = json.loads((D / "public-stage35-pressure-control.json").read_bytes())
    assert digest(raw) == metadata["prefix_sha256"]
    return raw.splitlines(keepends=True)


def test_historical_refusal_and_passing_real_controls(capsys):
    assert A["main"]([]) == 1
    result = json.loads(capsys.readouterr().out)
    assert not result["pressure_repeat_eligible"] and not result["ordinary_or_spending_authorized"]
    assert result["healthy_25_pressure_prefix_preserved"]
    assert result["windows"]["final-start"]["out_of_band_at"] == [25]
    assert result["windows"]["late"]["out_of_band_at"] == [8363, 8367, 8368, 8373, 8379, 8380, 8381]
    early = b"".join(gzip.decompress(A["START"]["FIXTURE"].read_bytes()).splitlines(keepends=True)[:26])
    assert A["positive_flows"](early) == (25, True)
    # This is a real healthy coarse response. It qualifies the window reader only.
    assert A["window"](b"".join(real_coarse()), "late", 0)["passed"]


def software_packet(folder, fault=None):
    # Tiny stand-ins exercise the admission wiring. The pressures and flows come from real files.
    lines = real_coarse()
    master = b"OUTER_ITER= 12500\nRESTART_SOL= YES\nMARKER_GILES= (outlet, STATIC_PRESSURE_1D, 100000, 0)\n"
    (folder / "master.cfg").write_bytes(master)
    physical = {
        k: digest(k.encode()) for k in ("zone_1_warm.cfg", "zone_2_warm.cfg", "inlet_leak.dat", "inlet_leak_0.dat")
    }
    plan = {
        "scope": A["SCOPE"],
        "solver_sha256": digest(b"test ELF"),
        "master_sha256": digest(master),
        "physical_inputs": physical,
        "shorts": {},
    }
    returned = {}
    for name, (start, count) in A["WINDOWS"].items():
        d = folder / name
        (d / "case").mkdir(parents=True)
        issue = "software-one-shared-guest-issue"
        boot = "test-boot"
        image = "test-image"
        physical_sha = digest(issue.encode())
        fields = [
            {"bytes": size, "sha256": digest(f"{name} {k}".encode())} for k, size in enumerate((977359481, 611669870))
        ]
        cmd = ["mpirun", "-np", "368", "SU2_CFD", "run.cfg"]
        if name == "final-start":
            origin = {
                "schema": "opencad.public-final-entrance/1",
                "identity": {"slot": "0.64/peak"},
                "mesh_sha256": A["MESH"],
                "command": cmd,
                "files": {f"zone{k}.bin": v for k, v in enumerate(fields)},
            }
        else:
            origin = {
                "rows": start,
                "issue_id": "source",
                "boot_id": "source-boot",
                "files": {f"restart_{k}.dat": v for k, v in enumerate(fields)},
            }
        start_pin = save(d / "origin.json", origin)
        shortened = digest(master.replace(b"12500", str(count).encode()))
        consumed = {f"initial_{k}.dat": f["sha256"] for k, f in enumerate(fields)}
        phase = {
            "input_sha256": {
                "mesh.su2": A["MESH"],
                "case/run.cfg": shortened,
                **{"case/" + k: v for k, v in {**consumed, **physical}.items()},
            },
            "first": {"decks": {"master": shortened}, "command": cmd, "consumed": consumed},
            "phase": "short",
            "steps": count,
            "pressure_pa": 100000,
            "solver_sha256": plan["solver_sha256"],
            "runtime_image": image,
        }
        if name == "late" and fault == "mixed":
            phase["first"]["consumed"] = {**consumed, "initial_0.dat": digest(b"foreign rotor")}
        phase_pin = save(d / "phase-plan.json", phase)
        plan["shorts"][name] = {"origin_sha256": start_pin, "phase_plan_sha256": phase_pin, "issue_id": issue}
        occ = save(
            d / "occurrence.json",
            {"issue_id": issue, "boot_id": boot, "physical_issue_sha256": physical_sha, "image": image},
        )
        returned[name] = {
            "phase-permit.json": save(
                d / "phase-permit.json",
                {
                    "issue_id": issue,
                    "mode": "short",
                    "occurrence_sha256": occ,
                    "phase_plan_sha256": phase_pin,
                    "image": image,
                },
            )
        }
        raw = b"".join(lines[: count + 1])
        if name == "final-start" and fault == "failed_pressure":
            raw = gzip.decompress(A["START"]["FIXTURE"].read_bytes())
        if name == "late" and fault == "unhealthy_flow":
            assert raw.count(b"0.5799317056") == 1
            raw = raw.replace(b"0.5799317056", b"-0.5799317056")
        (d / "case/history.csv").write_bytes(raw)
        returned[name]["native-receipt.json"] = save(
            d / "native-receipt.json",
            {
                "issue_id": issue,
                "boot_id": boot,
                "code": 0,
                "steps": count,
                "pressure_pa": 100000,
                "solver_sha256": plan["solver_sha256"],
                "runtime_image": image,
                "plan_sha256": physical_sha,
                "files": {"history.csv": {"bytes": len(raw), "sha256": digest(raw)}},
            },
        )
        ranks = 367 if fault == "wrong_ranks" and name == "late" else 368
        returned[name]["active-ranks.json"] = save(
            d / "active-ranks.json",
            {
                "issue_id": issue,
                "boot_id": boot,
                "mpi_ranks": list(range(ranks)),
                "rank_activity": {"cpu_active_ranks": ranks},
            },
        )
    plan_sha = save(folder / "plan.json", plan)
    handback_sha = save(folder / "handback.json", {"plan_sha256": plan_sha, "shorts": returned})
    return plan_sha, handback_sha


@pytest.mark.parametrize(
    "fault,code",
    [
        (None, 0),
        ("failed_pressure", 1),
        ("unhealthy_flow", 1),
        ("wrong_plan", 2),
        ("missing_origin", 2),
        ("mismatched_return", 2),
        ("mixed", 2),
        ("wrong_ranks", 2),
        ("partial", 2),
    ],
)
def test_candidate_entry(tmp_path, fault, code, capsys):
    plan, returned = software_packet(tmp_path, fault)
    if fault == "wrong_plan":
        plan = digest(b"other prospective plan")
    elif fault == "missing_origin":
        (tmp_path / "late/origin.json").unlink()
    elif fault == "mismatched_return":
        (tmp_path / "late/native-receipt.json").write_bytes(b"wrong boot")
    elif fault == "partial":
        (tmp_path / "late/case/history.csv").write_bytes(b"")
    assert A["main"](["--candidate", str(tmp_path), "--plan-sha256", plan, "--handback-sha256", returned]) == code
    report = json.loads(capsys.readouterr().out)
    assert report["pressure_repeat_eligible"] == (code == 0)
    assert not report["ordinary_or_spending_authorized"]
    if fault == "failed_pressure":
        assert report["windows"]["final-start"]["out_of_band_at"] == [25] and report["windows"]["late"]["passed"]


@pytest.mark.parametrize("missing,physical_fail,code", [
    ("late", True, 1), ("late", False, 2),
    ("final-start", True, 1), ("final-start", False, 2),
])
def test_partial_window(tmp_path, capsys, missing, physical_fail, code):
    # The sealed software packet uses original pressure rows and a controlled flow-sign fault.
    remaining = "late" if missing == "final-start" else "final-start"
    fault = {"late": "unhealthy_flow", "final-start": "failed_pressure"}[remaining]
    plan, _ = software_packet(tmp_path, fault if physical_fail else None)
    source = tmp_path / "handback.json"
    handback = json.loads(source.read_text())
    del handback["shorts"][missing]
    returned = save(source, handback)
    assert A["main"](["--candidate", str(tmp_path), "--plan-sha256", plan, "--handback-sha256", returned]) == code
    report = json.loads(capsys.readouterr().out)
    assert not report["pressure_repeat_eligible"]
    assert not report["ordinary_or_spending_authorized"]
    assert report["windows"][remaining]["passed"] == (not physical_fail)
    assert missing in report["unavailable_windows"]
    assert report["healthy_25_pressure_prefix_preserved"] == (None if missing == "final-start" else True)


@pytest.mark.parametrize("fault,code", [("failed_pressure", 1), (None, 2)])
def test_first_window_can_exclude_before_late_checkpoint_exists(tmp_path, capsys, fault, code):
    # Use the original fine prefix for the failure and a finite public pressure control for the pass.
    software_packet(tmp_path, fault)
    plan = json.loads((tmp_path / "plan.json").read_text())
    del plan["shorts"]["late"]
    plan_pin = save(tmp_path / "plan.json", plan)
    handback = json.loads((tmp_path / "handback.json").read_text())
    handback["plan_sha256"] = plan_pin
    args = ["--candidate", str(tmp_path), "--plan-sha256", plan_pin, "--handback-sha256"]
    # An unissued companion is never scientific evidence, even when its supplied files are complete.
    assert A["main"]([*args, save(tmp_path / "handback.json", handback)]) == 2
    rejected = json.loads(capsys.readouterr().out)
    assert "windows" not in rejected
    del handback["shorts"]["late"]
    assert A["main"]([*args, save(tmp_path / "handback.json", handback)]) == code
    report = json.loads(capsys.readouterr().out)
    assert not report["pressure_repeat_eligible"] and not report["ordinary_or_spending_authorized"]
    assert report["unavailable_windows"] == {"late": "Window not enrolled in this prospective plan"}
    assert report["windows"]["final-start"]["out_of_band_at"] == ([25] if fault else [])
