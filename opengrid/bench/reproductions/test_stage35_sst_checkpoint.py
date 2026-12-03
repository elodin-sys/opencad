"""Small portable guards for the two-study Stage 35 checkpoint and native scalar input."""

import hashlib
import json
import struct
import uuid

import pytest
from stage35_restart_history import donor_state
from stage35_restart_history import sst_checkpoint as sst


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def witness(mode="prior_k"):
    values = struct.pack("<3d", 0.0, 0.125, 0.25)
    header = [1, 4, 8, 3, 3, 2, 0, 0, 0, 0x1234, 0x2345, 0x4567, donor_state.fnv64(values)]
    epoch = "a" * 64
    raw = sst.HEADER.pack(b"SSTK0001", epoch.encode(), *header) + values
    current = 13
    used = current if mode == "identity" else header[-1]
    ack = (
        f"SSTKACK1 {epoch} {mode} 1 4 8 3 2 " + " ".join(f"{h:016x}" for h in [*header[9:], current, used]) + "\n"
    ).encode()
    return raw, ack, epoch, {"current_k": current, "consumed": used}


@pytest.mark.parametrize("mode", ["identity", "prior_k"])
def test_reads_both_actual_mode_operands(mode):
    raw, ack, epoch, receipt = witness(mode)
    header = sst.read_packet(raw, epoch, 1, 4)
    assert sst.actual_k(ack, epoch, mode, header, receipt)


@pytest.mark.parametrize(
    "fault",
    [
        "wrong zone",
        "wrong rank",
        "other update",
        "corrupted scalar",
        "missing halo",
        "negative",
        "foreign epoch",
        "mixed mode",
        "false consumed",
    ],
)
def test_refuses_mixed_packets_and_returned_scalar(fault):
    raw, ack, epoch, receipt = witness()
    if fault == "other update":
        buf = bytearray(raw)
        struct.pack_into("<Q", buf, 72 + 8 * 6, 1)
        raw = bytes(buf)
    elif fault == "corrupted scalar":
        raw = raw[:-1] + bytes([raw[-1] ^ 1])
    elif fault == "missing halo":
        raw = raw[:-8]
    elif fault == "negative":
        payload = struct.pack("<3d", 1, 2, -1.0)
        buf = bytearray(raw[: sst.HEADER.size])
        struct.pack_into("<Q", buf, 72 + 8 * 12, donor_state.fnv64(payload))
        raw = bytes(buf) + payload
    elif fault == "foreign epoch":
        epoch = "b" * 64
    elif fault == "mixed mode":
        ack = ack.replace(b"prior_k", b"identity")
    elif fault == "false consumed":
        receipt["consumed"] = receipt["current_k"]
    with pytest.raises(ValueError):
        header = sst.read_packet(raw, epoch, int(fault != "wrong zone"), 3 if fault == "wrong rank" else 4)
        sst.actual_k(ack, epoch, "prior_k", header, receipt)


def study(attempt):
    return {
        "attempt": attempt,
        **{
            n: digest(f"{attempt}/{n}".encode())
            for n in ("calibration_entry_sha256", "method_sha256", "study_release_sha256")
        },
    }


@pytest.mark.parametrize("fault", [None, "reversed", "reused authority", "missing control", "unexpected old precursor"])
def test_distinct_enrolled_precursors(fault):
    studies = {"checkpoint": study(5), "uninterrupted": study(9)}
    plan = {
        "precursors": studies,
        "component": "solver",
        "resumed_deck_sha256": "a" * 64,
        "donor_state": "S2RING01",
        "sst_checkpoint": "SSTK0001",
    }
    if fault == "reversed":
        studies["checkpoint"], studies["uninterrupted"] = studies["uninterrupted"], studies["checkpoint"]
    elif fault == "reused authority":
        studies["uninterrupted"]["calibration_entry_sha256"] = studies["checkpoint"]["calibration_entry_sha256"]
    elif fault == "missing control":
        del studies["uninterrupted"]
    elif fault == "unexpected old precursor":
        plan["precursor"] = study(3)
    if fault:
        with pytest.raises(ValueError):
            sst.precursor_pair(plan)
    else:
        assert sst.precursor_pair(plan) == (studies["checkpoint"], studies["uninterrupted"])


@pytest.mark.parametrize(
    "fault", [None, "use neutral as repair", "different row", "failed native", "previous control", "other rank ELF"]
)
def test_source_bound_original_roles(tmp_path, fault):
    mode = "prior_k"
    elf = "c" * 64
    first = study(9)
    previous = {"writer": "previous-writer", "identity": "previous-neutral"}
    issue = {
        "occurrence": str(uuid.uuid4()),
        "role": mode,
        "source": {"initial_0.dat": "source"},
        "release": first["study_release_sha256"],
        "enrollment": first["calibration_entry_sha256"],
        "previous": previous,
    }
    if fault == "different row":
        issue["enrollment"] = "d" * 64
    if fault == "previous control":
        issue["previous"] = {"writer": "different"}

    def save(name, obj):
        dest = tmp_path / name
        dest.write_text(json.dumps(obj))
        return {"path": name, "sha256": digest(dest.read_bytes())}

    issued = save("issue.json", issue)
    returned = {
        "registration": first["calibration_entry_sha256"],
        "study_release": first["study_release_sha256"],
        "issue_sha256": issued["sha256"],
        "native_exit": 143 if fault == "failed native" else 0,
        "role": mode,
        "accepted": True,
        "physics": {"physically_readable": True},
        "rank_elf_sha256": dict.fromkeys(map(str, range(8)), elf),
    }
    if fault == "other rank ELF":
        returned["rank_elf_sha256"]["7"] = "different"
    ret = save("return.json", returned)
    verified = save("verify.json", {"return_sha256": ret["sha256"]})
    arm = {"issue": issued, "return": ret, "verified": verified}
    originals = {mode: {n: a["sha256"] for n, a in (("issue", issued), ("return", ret), ("verify", verified))}}
    if fault == "use neutral as repair":
        originals[mode]["issue"] = digest(b"neutral")

    def pinned(directory, ref):
        path = directory / ref["path"]
        assert digest(path.read_bytes()) == ref["sha256"]
        return path

    args = (tmp_path, arm, mode, first, originals, elf, issue["source"], previous, pinned)
    if fault:
        with pytest.raises(ValueError):
            sst.raw_record(*args)
    else:
        assert sst.raw_record(*args) == (issue, returned)


@pytest.mark.parametrize("order", ["valid", "control first", "after campaign", "different method"])
def test_campaign_reads_both_prior_native_registrations(tmp_path, order):
    import campaign_qualification as campaign
    import yaml
    from test_campaign_qualification import enroll

    studies, rows = {}, []
    for arm, attempt in (("checkpoint", 117), ("uninterrupted", 125)):
        params = study(attempt)
        row = {
            "case": "stage-35",
            "attempt": attempt,
            "change": f"{params['method_sha256']} {params['study_release_sha256']}",
        }
        params["calibration_entry_sha256"] = digest(json.dumps(row, sort_keys=True, separators=(",", ":")).encode())
        studies[arm] = params
        rows.append(row)
    plan = {
        "component": "solver",
        "resumed_deck_sha256": "c" * 64,
        "precursors": studies,
        "donor_state": "S2RING01",
        "sst_checkpoint": "SSTK0001",
    }
    h, log = enroll(tmp_path, {"repair_claims": {campaign.stage_restart.CLAIM: plan}}, {})
    document = yaml.safe_load(log.read_bytes())
    campaign_rows = document["entries"]
    if order == "different method":
        rows[1]["change"] = "unrelated study"
    if order == "control first":
        rows.reverse()
    document["entries"] = (
        rows + campaign_rows if order != "after campaign" else [rows[0], campaign_rows[0], rows[1], *campaign_rows[1:]]
    )
    log.write_text(yaml.safe_dump(document))
    if order == "valid":
        assert campaign.authority(h, log)[0].is_file()
    else:
        with pytest.raises(ValueError):
            campaign.authority(h, log)


@pytest.mark.parametrize("native,verified", [(False, False), (None, None), (True, False), (False, True)])
def test_an_independently_refused_uninterrupted_role_cannot_qualify(native, verified):
    later = study(119)
    verdict = {
        "return_sha256": "receipt",
        "occurrence_id": "original",
        "actual_elf": "elf",
        "accepted": verified,
        "row": later["calibration_entry_sha256"],
        "study_release": later["study_release_sha256"],
    }
    with pytest.raises(ValueError, match="ordinary native occurrence"):
        sst.ordinary_verdict(verdict, "receipt", "original", "elf", later, native)
