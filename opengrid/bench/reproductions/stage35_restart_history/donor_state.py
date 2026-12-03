"""Authenticate the optional S2RING01 donor state, including the native post-install readback."""

import hashlib
import json
import math
import re
import struct
import uuid
from datetime import datetime
from pathlib import Path

# #110 one-update stock and carried-CFL masters have the same physical configuration after dropping CFL_NUMBER.
MASTER_SETTINGS = "e3fa99eca7c47d737e6281a55dd61170b97d2c36e25225e1e069e34e7299a796"
SHARDS = {f"z{z}-r{r}.bin": (z, r) for z in range(2) for r in range(8)}
FORMAT = "S2RING01"
# Remaining products of the original U0→U1 run when the source collector returns all seven (#110 release).
U1_OBSERVATIONS = {
    "run.csv": "fa162ac6f42a66923216c963bc15cea6b31df17470bf7cb3ca9e01cb2fd63fce",
    "history_0.csv": "d4289fa57f6fa96421f346ebca594bed94663a80639e868ba8777e1d46293dcc",
    "history_1.csv": "0d17953c5b9d1fe976c8d58663a1c77e1499a2dcab52353cec92bb87d44ddd82",
    "surface_flow_0.dat": "2798b6d707d96b551037963ea3f68309c22c3ad31dd814aa59cebd6e76ee49bc",
    "surface_flow_1.dat": "d121862fd9cc139bcf7809b25f1372afcbd09c9126abb4b784eaa2dcbca265e9",
}


def fnv64(raw):
    value = 0xCBF29CE484222325
    for byte in raw:
        value = ((value ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return value


def readback(raw, epoch, z, r):
    """Match the native wire header, finite little-endian payload and FNV-1a of header + payload."""
    header = re.match(rb"S2RING01 ([0-9a-f]{64}) (\d+) (\d+) (\d+) (\d+)\n", raw)
    section = re.search(rb"\nDATA (\d+)\n", raw)
    if not header or not section or header[1] != epoch.encode() or tuple(map(int, header.groups()[1:4])) != (z, r, 8):
        raise ValueError("Wrong donor epoch, zone, rank or span layout")
    count, span = int(section[1]), int(header[5])
    payload = raw[section.end() : -8]
    if (
        span < 1
        or len(payload) != count * 8
        or count % (16 * (span + 1))
        or not all(math.isfinite(x) for (x,) in struct.iter_unpack("<d", payload))
    ):
        raise ValueError("Invalid donor payload")
    fnv = fnv64(raw[:-8])
    if raw[-8:] != struct.pack("<Q", fnv):
        raise ValueError("Donor checksum differs from the produced native shard")
    return f"{epoch} {z} {r} 8 {count} {fnv:016x}\n".encode("ascii"), count, span


def bundle(directory, arm, entered, u1, elf, pinned):
    capture_path = pinned(directory, arm["capture"])
    complete_path = pinned(directory, arm["bundle"])
    capture, complete = json.loads(capture_path.read_bytes()), json.loads(complete_path.read_bytes())
    case = complete_path.parent
    if (
        capture_path != case / "capture.json"
        or complete_path != case / "complete.json"
        or {f.name for f in case.iterdir()} != set(SHARDS) | {"capture.json", "complete.json"}
    ):
        raise ValueError("Incomplete or mixed donor-state bundle")
    epoch = capture["epoch"]
    context = capture["context"]
    cfg_hash = hashlib.sha256(
        json.dumps(context["master_flow_configuration"], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    files = {
        name: entered[name] for name in ("zone_1_warm.cfg", "zone_2_warm.cfg", "inlet_leak.dat", "inlet_leak_0.dat")
    }
    files["../mesh.su2"] = entered["mesh.su2"]
    if (
        not isinstance(epoch, str)
        or not re.fullmatch("[a-f0-9]{64}", epoch)
        or capture["ranks"] != 8
        or capture["source_cfl"] != "10"
        or capture["source_deck"] != entered["run.cfg"]
        or capture["source_fields"] != [entered["initial_0.dat"], entered["initial_1.dat"]]
        or cfg_hash != MASTER_SETTINGS
        or context["elf"] != elf
        or context["files"] != files
    ):
        raise ValueError("Donor writer differs in U0, ELF, physical configuration, mesh, leak, ranks or source deck")
    if (
        complete != {**capture, "shards": complete["shards"], "checkpoint_fields": u1}
        or set(complete["shards"]) != set(SHARDS)
        or set(capture) & {"shards", "checkpoint_fields"}
    ):
        raise ValueError("Donor complete manifest does not seal this capture and original U1 pair")
    expected_receipts, live, spans = {}, [0, 0], [set(), set()]
    for name, (z, r) in SHARDS.items():
        path = pinned(case, {"path": name, "sha256": complete["shards"][name]})
        text, count, span = readback(path.read_bytes(), epoch, z, r)
        expected_receipts[f"read-z{z}-r{r}.txt"] = text
        live[z] += count
        spans[z].add(span)
    if not all(live) or any(len(values) != 1 for values in spans):
        raise ValueError("Donor-state writer returned an empty zone or inconsistent rank layouts")
    return epoch, complete["shards"], expected_receipts


def writer(directory, arm, issue, returned, entered, u1, elf, pinned):
    epoch, shards, expected_receipts = bundle(directory, arm, entered, u1, elf, pinned)
    fields = {f"restart_{z}.dat": value for z, value in enumerate(u1)}
    originals = {**U1_OBSERVATIONS, **fields}
    if returned["outputs_sha256"] not in (fields, originals):
        raise ValueError("Donor writer did not return the original U1 fields or observed seven-file control")
    if set(arm["outputs"]) not in (fields.keys(), originals.keys()):
        raise ValueError("Donor writer must independently supply both original U1 fields")
    for name, ref in arm["outputs"].items():
        if ref["sha256"] != returned["outputs_sha256"][name]:
            raise ValueError("Donor writer output differs from its native receipt")
        pinned(directory, ref)
    capture_key = {"epoch": epoch, "capture_sha256": arm["capture"]["sha256"]}
    if issue["ring_capture"] != capture_key or returned["ring_capture"] != {
        **capture_key,
        "complete_sha256": arm["bundle"]["sha256"],
        "written_shards_sha256": shards,
    }:
        raise ValueError("Donor bundle lacks its own native writer issue and return")
    link = {
        "epoch": epoch,
        "complete_sha256": arm["bundle"]["sha256"],
        "writer_issue_sha256": arm["issue"]["sha256"],
        "writer_return_sha256": arm["return"]["sha256"],
    }
    return link, shards, expected_receipts


def consumer(directory, arm, issue, returned, link, expected_receipts, pinned):
    if issue["ring_bundle"] != link or returned["ring_bundle"] != link:
        raise ValueError("Resumed native input does not identify its exact donor writer and sealed manifest")
    proof = (directory / arm["read_receipts"]).resolve(strict=True)
    token = issue["read_receipt_uuid"]
    parsed = uuid.UUID(token)
    if (
        parsed.version != 4
        or token != str(parsed)
        or token not in proof.name
        or returned["read_receipt_uuid"] != token
        or issue["read_receipts_initially_empty"] is not True
        or returned["read_receipts_collected_fresh"] is not True
    ):
        raise ValueError("Native restore proofs need a fresh occurrence-specific acquisition directory")
    recorded = returned["read_receipts_sha256"]
    acquisition = json.loads(pinned(directory, arm["acquisition"]).read_bytes())
    acquired_files = returned["native_read_receipt_acquisition"]
    issued_at = datetime.fromisoformat(issue["issued_at"])
    if issued_at.tzinfo is None:
        raise ValueError("Missing native issue timezone for the receipt acquisition")
    if (
        arm["acquisition"]["sha256"] != issue["acquisition_sha256"]
        or acquisition["present_before_issue"] != []
        or acquisition["issued_at"] != issue["issued_at"]
        or acquisition["occurrence_id"] != issue["occurrence_id"]
        or acquisition["read_receipt_uuid"] != token
        or token == issue["occurrence_id"]
        or acquisition["directory"] != issue["read_receipts"]
        or returned["read_receipts"] != issue["read_receipts"]
        or Path(acquisition["directory"]).name != proof.name
        or type(acquisition["directory_inode"]) is not int
        or acquisition["directory_inode"] <= 0
        or set(acquired_files) != set(expected_receipts)
    ):
        raise ValueError("The independently collected proof directory is not the one reserved before this issue")
    if set(recorded) != set(expected_receipts) or {file.name for file in proof.iterdir()} != set(expected_receipts):
        raise ValueError("Incomplete or mixed native donor read receipts")
    inodes = {acquisition["directory_inode"]}
    for name, expected in expected_receipts.items():
        original = acquired_files[name]
        if (
            original["device"] != acquisition["directory_device"]
            or type(original["inode"]) is not int
            or original["inode"] <= 0
            or original["inode"] in inodes
            or type(original["ctime_ns"]) is not int
            or original["ctime_ns"] // 1000 < int(issued_at.timestamp() * 1_000_000)
        ):
            raise ValueError("Missing or reused native read-receipt file identity")
        inodes.add(original["inode"])
        path = pinned(proof, {"path": name, "sha256": recorded[name]})
        if path.read_bytes() != expected:
            raise ValueError(f"{name} does not attest the installed shard")
