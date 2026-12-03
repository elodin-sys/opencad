"""A manufactured writer, a separately issued consumer and genuine printed U2 reference histories."""

import json
import struct
import uuid

import campaign_qualification as gate
import pytest
import yaml
from test_campaign_qualification import enroll, pin, put

pytest_plugins = ["test_campaign_qualification"]


def file_ref(root, path, data):
    path.write_bytes(data)
    return {"path": str(path.relative_to(root)), "sha256": gate.sha(path)}


@pytest.fixture
def donor_panel(coupled, monkeypatch):
    root, release, review, arms = coupled
    stage = gate.stage_restart
    donor = stage.donor_state
    traces, provenance = stage.check.load_fixture()
    fields = {f"restart_{i}.dat": file_ref(root, root / f"U1_{i}", f"U1 {i}".encode()) for i in range(2)}
    u1 = [ref["sha256"] for ref in fields.values()]
    provenance["restart_input_sha256"] = {str(i): sha for i, sha in enumerate(u1)}
    monkeypatch.setattr(stage.check, "load_fixture", lambda: (traces, provenance))
    cfg = {"SOLVER": "RANS", "OUTER_ITER": "1"}
    monkeypatch.setattr(donor, "MASTER_SETTINGS", pin(json.dumps(cfg, sort_keys=True, separators=(",", ":"))))
    method, study = pin("donor method"), pin("study release")
    row = {"case": "stage-35", "attempt": 113, "change": f"Prospectively enrolled method {method}, release {study}."}
    entry = pin(json.dumps(row, sort_keys=True, separators=(",", ":")))
    authority = {"study_release_sha256": study, "calibration_entry_sha256": entry}
    plan = release["repair_claims"][stage.CLAIM]
    plan.update(donor_state="S2RING01", precursor={**authority, "method_sha256": method, "attempt": 113})
    entered = stage.inputs("uninterrupted", provenance, plan["resumed_deck_sha256"])
    entered["run.cfg"] = provenance["records"]["original"]["input_deck_sha256"]
    entered["zone_1_warm.cfg"] = stage.U1_ROTOR_DECK
    elf, epoch = pin("stage-35solver"), pin("capture epoch")
    ctx_files = {k: entered[k] for k in ("zone_1_warm.cfg", "zone_2_warm.cfg", "inlet_leak.dat", "inlet_leak_0.dat")}
    ctx_files["../mesh.su2"] = entered["mesh.su2"]
    capture = {
        "epoch": epoch,
        "ranks": 8,
        "source_cfl": "10",
        "source_deck": entered["run.cfg"],
        "source_fields": list(stage.U0),
        "context": {"elf": elf, "master_flow_configuration": cfg, "files": ctx_files},
    }
    bundle = root / "bundle"
    token = str(uuid.uuid4())
    proof = root / ("proof-" + token)
    bundle.mkdir()
    proof.mkdir()
    cref = put(root, "bundle/capture.json", capture)
    shards, read = {}, {}
    for name, (z, r) in donor.SHARDS.items():
        span, count = 2, 0 if r == 7 else 48
        layout = "" if not count else "mix 1 2\n0x1p-2 17,\n0x1p-1 42,\n"
        wire = (
            f"S2RING01 {epoch} {z} {r} 8 {span}\n{layout}DATA {count}\n".encode() + struct.pack("<d", r + 0.5) * count
        )
        checksum = 14695981039346656037
        for byte in wire:
            checksum = (checksum ^ byte) * 1099511628211 % (1 << 64)
        shards[name] = file_ref(root, bundle / name, wire + struct.pack("<Q", checksum))["sha256"]
        nm = f"read-z{z}-r{r}.txt"
        read[nm] = file_ref(root, proof / nm, f"{epoch} {z} {r} 8 {count} {checksum:016x}\n".encode())["sha256"]
    seal = put(root, "bundle/complete.json", {**capture, "shards": shards, "checkpoint_fields": u1})
    cap = {"epoch": epoch, "capture_sha256": cref["sha256"]}
    writer_issue = put(
        root,
        "writer-issue",
        {
            "schema": "opengrid.stage35-restart-issue/1",
            **authority,
            "role": "donor_writer",
            "occurrence_id": "writer",
            "inputs_sha256": entered,
            "ring_capture": cap,
        },
    )
    writer_return = put(
        root,
        "writer-return",
        {
            "schema": "opengrid.stage35-restart-return/1",
            **authority,
            "issue_sha256": writer_issue["sha256"],
            "role": "donor_writer",
            "occurrence_id": "writer",
            "native_exit_code": 0,
            "rank_elf_sha256": dict.fromkeys(map(str, range(8)), elf),
            "loaded_inputs_sha256": entered,
            "outputs_sha256": {k: v["sha256"] for k, v in fields.items()},
            "ring_capture": {**cap, "complete_sha256": seal["sha256"], "written_shards_sha256": shards},
        },
    )
    arms["donor_writer"] = {
        "issue": writer_issue,
        "return": writer_return,
        "capture": cref,
        "bundle": seal,
        "outputs": fields,
    }
    link = {
        "epoch": epoch,
        "complete_sha256": seal["sha256"],
        "writer_issue_sha256": writer_issue["sha256"],
        "writer_return_sha256": writer_return["sha256"],
    }
    for role in stage.ARMS:
        arm = arms[role]
        issue = json.loads((root / arm["issue"]["path"]).read_bytes())
        result = json.loads((root / arm["return"]["path"]).read_bytes())
        del issue["campaign_release_sha256"]
        issue.update(authority)
        result.update(authority)
        if role == "resumed":
            loaded = {**stage.inputs(role, provenance, plan["resumed_deck_sha256"]), **shards}
            arm["read_receipts"] = proof.name
            issued = "2026-11-30T10:00:00+00:00"
            acquisition = {
                "occurrence_id": role,
                "read_receipt_uuid": token,
                "directory": proof.name,
                "present_before_issue": [],
                "directory_device": 12,
                "directory_inode": 11,
                "issued_at": issued,
            }
            arm["acquisition"] = put(root, "receipt-acquisition.json", acquisition)
            issue.update(
                ring_bundle=link,
                inputs_sha256=loaded,
                read_receipt_uuid=token,
                read_receipts_initially_empty=True,
                read_receipts=proof.name,
                acquisition_sha256=arm["acquisition"]["sha256"],
                issued_at=issued,
            )
            result.update(
                ring_bundle=link,
                loaded_inputs_sha256=loaded,
                read_receipt_uuid=token,
                read_receipts_collected_fresh=True,
                read_receipts_sha256=read,
                read_receipts=proof.name,
                native_read_receipt_acquisition={
                    k: {"device": 12, "inode": 100 + i, "ctime_ns": 1796050000000000000} for i, k in enumerate(read)
                },
            )
        arm["issue"] = put(root, role + "-new-issue", issue)
        result["issue_sha256"] = arm["issue"]["sha256"]
        arm["return"] = put(root, role + "-new-return", result)
    return root, release, review, arms, row


@pytest.mark.parametrize(
    "defect",
    [
        None,
        "absent writer",
        "writer occurrence reuse",
        "writer wrong ELF",
        "wrong U1",
        "new input omitted",
        "extra shard",
        "missing empty rank",
        "foreign receipt",
        "stale acquisition",
        "old native proof",
        "wrong bundle",
        "unknown prior study",
        "late study",
        "mismatched native study",
        "wrong zone deck",
    ],
)
def test_registered_stage_donor_claim(donor_panel, defect):
    root, release, review, arms, row = donor_panel
    claim = gate.stage_restart.CLAIM
    writer, resumed = arms["donor_writer"], arms["resumed"]
    changed = writer if defect in {"writer wrong ELF", "wrong U1", "wrong zone deck"} else resumed
    rc = json.loads((root / changed["return"]["path"]).read_bytes())
    if defect == "absent writer":
        del arms["donor_writer"]
    elif defect == "writer occurrence reuse":
        issue = json.loads((root / resumed["issue"]["path"]).read_bytes())
        issue["occurrence_id"] = rc["occurrence_id"] = "writer"
        resumed["issue"] = put(root, "repeat.json", issue)
        rc["issue_sha256"] = resumed["issue"]["sha256"]
    elif defect == "writer wrong ELF":
        rc["rank_elf_sha256"]["0"] = pin("old ELF")
    elif defect == "wrong U1":
        rc["outputs_sha256"]["restart_0.dat"] = pin("other U1")
    elif defect == "new input omitted":
        del rc["loaded_inputs_sha256"]["z0-r4.bin"]
    elif defect == "extra shard":
        (root / "bundle/z1-r8.bin").write_bytes(b"old data")
    elif defect == "missing empty rank":
        (root / "bundle/z1-r7.bin").unlink()
    elif defect == "foreign receipt":
        proof = root / resumed["read_receipts"]
        ref = file_ref(root, proof / "read-z0-r1.txt", (proof / "read-z1-r1.txt").read_bytes())
        rc["read_receipts_sha256"]["read-z0-r1.txt"] = ref["sha256"]
    elif defect == "stale acquisition":
        rc["read_receipts_collected_fresh"] = False
    elif defect == "old native proof":
        rc["native_read_receipt_acquisition"]["read-z1-r0.txt"]["ctime_ns"] = 1
    elif defect == "wrong bundle":
        rc["ring_bundle"]["writer_return_sha256"] = pin("other occurrence")
    elif defect == "mismatched native study":
        rc["study_release_sha256"] = pin("another study")
    elif defect == "wrong zone deck":
        rc["loaded_inputs_sha256"]["zone_1_warm.cfg"] = gate.stage_restart.ZONE_DECKS[0]
    changed["return"] = put(root, "edited-return", rc)
    key, log = enroll(root, release, review)
    document = yaml.safe_load(log.read_bytes())
    document["entries"].insert(1 if defect == "late study" else 0, row)
    if defect == "unknown prior study":
        document["entries"][0]["change"] = "Different native issue"
    log.write_text(yaml.safe_dump(document))
    if defect in {"late study", "unknown prior study"}:
        with pytest.raises(ValueError, match="precursor"):
            gate.assess(key)
        return
    code, report = gate.assess(key)
    assert code == (2 if defect else 0), report["repair_claims"]
    if defect is None:
        evidence = report["repair_claims"][claim]["evidence"]
        assert evidence["donor_state"]["installed_shards_verified"] == 16
        assert evidence["resumed_history_comparison"]["physical_columns"] == 98
