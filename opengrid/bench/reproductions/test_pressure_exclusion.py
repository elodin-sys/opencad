"""Controls for a deliberate stop whose full-success native receipt is absent."""

import base64
import csv
import gzip
import io
import json
import runpy
from pathlib import Path

import pytest
from test_stage35_pressure_repeat import A, D, digest, save, software_packet


def stopped_packet(folder, monkeypatch, fault=None):
    """Keep real measured pressures and both station flows. All issue and rank records here are software controls."""
    ed25519 = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")

    software_packet(folder)
    plan, collection = [json.loads((folder / n).read_bytes()) for n in ("plan.json", "handback.json")]
    guest = runpy.run_path(str(D / "stage35_short_pressure.py"))
    key = ed25519.Ed25519PrivateKey.generate()
    # The built-in public key never changes. This test owns its own isolated signing key.
    loader = runpy.run_path

    def run_path(path, *args, **kwargs):
        module = loader(path, *args, **kwargs)
        if Path(path).name == "stage35_short_pressure.py":
            module["signed"].__globals__["KEY"] = key.public_key().public_bytes_raw()
        return module

    monkeypatch.setattr(runpy, "run_path", run_path)
    plan["solver_sha256"] = guest["ELF"]
    plan["physical_inputs"] = {k.split("/", 1)[1]: v for k, v in guest["FINE_INPUTS"].items() if k.startswith("case/")}
    late = folder / "late"
    record = collection["shorts"]["late"]
    target = plan["shorts"]["late"]
    source = json.loads((late / "origin.json").read_bytes())
    phase = json.loads((late / "phase-plan.json").read_bytes())
    phase["input_sha256"].update(guest["FINE_INPUTS"])
    phase["solver_sha256"] = guest["ELF"]
    target["phase_plan_sha256"] = save(late / "phase-plan.json", phase)
    permit = json.loads((late / "phase-permit.json").read_bytes())
    permit.update(phase_plan_sha256=target["phase_plan_sha256"], latest_guest_finish_epoch=1900, max_native_s=120)
    record["phase-permit.json"] = save(late / "phase-permit.json", permit)
    del record["native-receipt.json"]
    (late / "native-receipt.json").unlink()
    (late / "case/history.csv").unlink()
    # Preserve the near-identical pressure sequence, relabel only the short restart's new local outer index.
    data = gzip.decompress((D / "public-stage35-pressure-window.csv.gz").read_bytes())
    assert digest(data) == A["WINDOW"]["NATIVE_SHA256"]
    reader = csv.reader(io.StringIO(data.decode()), skipinitialspace=True)
    head = [s.strip() for s in next(reader)]
    col = head.index("Outer_Iter")
    src = io.StringIO(newline="")
    csvout = csv.writer(src, lineterminator="\n")
    csvout.writerow(head)
    for i, row in enumerate(reader):
        if i == 27:
            break
        assert float(row[col]) == 8339 + i
        row[col] = str(i)
        csvout.writerow(row)
    raw = src.getvalue().encode()
    prefix = late / "short-pressure-result"
    prefix.mkdir()
    registrar = {
        "scope": guest["SCOPE"],
        "ordinary": False,
        "formal_arm": False,
        "allow_long": False,
        "provider_operations": False,
        "steps": 44,
        "fixed_window": [0, 43],
        "requested_pa": 100000,
        "tolerance_pa": 250,
        "ranks": 368,
        "checkpoint_scope": "new-matched-public-occurrence",
        "original_issue": source["issue_id"],
        "original_boot": source["boot_id"],
        "original_first_outer": 8339,
        "new_issue": permit["issue_id"],
        "new_boot": "test-boot",
        "native_argv": ["mpirun", "-np", "368", "SU2_CFD", "run.cfg"],
        "max_native_s": 150,
        "issued_epoch": 1000,
        "expires_epoch": 2000,
        "source_final_volumes_sha256": target["origin_sha256"],
        "source_actual_master_sha256": plan["master_sha256"],
        "source_occurrence_sha256": digest(b"original occurrence"),
        "phase_permit_sha256": record["phase-permit.json"],
        "sources": {
            n: guest["sha"](D / n)
            for n in ("stage35_pressure_window.py", "stage35_short_pressure.py", "stage35_pressure_observer.py")
        },
    }
    payload = json.dumps(registrar, sort_keys=True, separators=(",", ":")).encode()
    envelope = {"grant": registrar, "signature_base64": base64.b64encode(key.sign(payload)).decode()}
    if fault == "changed_scope":
        envelope["grant"]["requested_pa"] = 99000
    record["short-pressure-grant.json"] = target["stop_grant_sha256"] = save(
        late / "short-pressure-grant.json", envelope
    )
    pair = {role: stamp["sha256"] for role, stamp in zip(("rotor", "stator"), source["files"].values(), strict=True)}
    config = guest["config"](permit["issue_id"], "native-short-44", pair)
    e = save(prefix / "engineering-window.json", config)
    obs = guest["OBS"]
    observer = obs["Observer"](
        obs["Binding"](obs["SCOPE"], "native-short-44", 100000, permit["issue_id"], e, tuple(pair.values())),
        receipt_directory=prefix / "pressure",
        on_excluded=lambda: None,
    )
    observer.feed(raw)
    observation = observer.finish(reaped_exit_code=-15)
    assert observation["first_exclusion"]["row"]["outer"] == 24
    save(
        prefix / "entering-fields-verified.json",
        {
            "source_issue": source["issue_id"],
            "source_boot": source["boot_id"],
            "original_completed_outer": 8338,
            "status": "complete_entering_pair_verified",
            "source_occurrence_sha256": registrar["source_occurrence_sha256"],
            "source_final_volumes_sha256": target["origin_sha256"],
            "files": dict(zip(pair, source["files"].values(), strict=True)),
        },
    )
    (late / "case/run.csv").write_bytes(raw if fault != "truncated" else raw.splitlines(keepends=True)[0])
    receipt = {
        "transport": "closed-file-producer" if fault == "fixture" else "native",
        "ordinary_or_formal_credit": False,
        "provider_operations": 0,
        "native_or_fixture_exit": -15,
        "sigterm_sent_to_owned_child": fault != "external_stop",
        "sigkill_escalation_sent": False,
        "entry_status": "fixed_window_excluded",
        "pressure": "fixed_window_excluded",
        "complete_pressure_rows": 27,
        "first_error_native_outer": 24,
        "original_reference_outer": 8363,
        "entering_fields": "complete_entering_pair_verified",
        "pressure_receipt_sha256": digest((prefix / "pressure/termination.json").read_bytes()),
    }
    save(prefix / "entry-return.json", receipt)
    for name in ["case/run.csv", *(str(v.relative_to(late)) for v in prefix.rglob("*") if v.is_file())]:
        record[name] = digest((late / name).read_bytes())
    if fault == "rank":
        active = json.loads((late / "active-ranks.json").read_bytes())
        active["rank_activity"]["cpu_active_ranks"] = 367
        record["active-ranks.json"] = save(late / "active-ranks.json", active)
    del collection["shorts"]["final-start"]
    p = save(folder / "plan.json", plan)
    collection["plan_sha256"] = p
    return p, save(folder / "handback.json", collection)


@pytest.mark.parametrize("fault", [None, "truncated", "fixture", "changed_scope", "external_stop", "rank"])
def test_early_failure_only(tmp_path, monkeypatch, capsys, fault):
    plan, collection = stopped_packet(tmp_path, monkeypatch, fault)
    code = A["main"](["--candidate", str(tmp_path), "--plan-sha256", plan, "--handback-sha256", collection])
    result = json.loads(capsys.readouterr().out)
    assert not result["pressure_repeat_eligible"] and not result["ordinary_or_spending_authorized"]
    assert code == (1 if fault is None else 2)
    if fault is None:
        late = result["windows"]["late"]
        assert late["first_out_of_band_at"] == 8363 and late["observed_rows"] == 27 and not late["passed"]
        assert late["observed_reference_range"] == [8339, 8365]
        campaign = runpy.run_path(str(D / "campaign_qualification.py"))
        required = campaign["candidate_outputs"]("pressure-repeat", {"directory": "."}, tmp_path, result)
        assert required == {"late": digest((tmp_path / "late/case/run.csv").read_bytes())}
    else:
        assert "late" in result["unavailable_windows"]
