"""Require two complete fields from one authenticated return before accepting a warm checkpoint."""

import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage35_five_update.checkpoint_custody import assess
from stage35_thermal import BASE_FIELDS, GRID_VELOCITY


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def write(path, content):
    blob = json.dumps(content).encode()
    path.write_bytes(blob)
    return digest(blob)


def native_case(run, temperatures=(106., 245.)):
    source = run / "case"
    retained = run / "retained"
    source.mkdir()
    retained.mkdir()
    inputs, archive, raw = {}, {}, {}
    for i, (fields, temp) in enumerate(zip((BASE_FIELDS + GRID_VELOCITY, BASE_FIELDS), temperatures, strict=True)):
        header = struct.pack("<5i", 535532, len(fields), 2, 0, 0)
        header += b"".join(f.encode().ljust(33, b"\0") for f in fields)
        cells = np.zeros((2, len(fields)), dtype="<f8")
        cells[:, 3] = cells[:, 9] = 1.
        initial = header + cells.tobytes()
        donor = f"initial_{i}.dat"
        (source / donor).write_bytes(initial)
        inputs[donor] = digest(initial)
        cells[:, 7] = np.asarray([300., temp]) * (287.058 / .4)
        native = header + cells.tobytes()
        name = f"restart_{i}.dat"
        raw[name] = {"size": len(native), "sha256": digest(native)}
        wire = bytearray()
        for pos in range(0, len(native), 95):
            chunk = native[pos:pos + 95]
            xor = bytes(a ^ b for a, b in zip(chunk, initial[pos:pos + 95], strict=True))
            encoded = zlib.compress(b"".join(xor[x::8] for x in range(8)))
            wire += struct.pack("<II", len(chunk), len(encoded)) + encoded
        archive[name] = raw[name] | {"encoding": "xor-byte-planes-zlib", "reference": donor,
                                     "path": name + ".blocks", "encoded_sha256": digest(wire)}
        (retained / (name + ".blocks")).write_bytes(wire)
    issue = write(run / "issue.json", {"epoch": "sample", "inputs": inputs})
    guest = write(run / "guest-receipt.json", {"epoch": "sample", "exit": 0, "stop": None, "files": raw})
    custody = write(run / "custody.json", {"original_guest_receipt_sha256": guest, "files": archive})
    name = run / "exit.json"
    pin = write(name, {"issue_sha256": issue, "custody_sha256": custody, "guest": 0, "container": 0, "stop": None})
    return name, pin, [v["sha256"] for v in raw.values()]


@pytest.mark.parametrize(("temperature", "status", "cold"), [(106., "pass", 0), (99., "fail", 1)])
def test_complete_pair(tmp_path, temperature, status, cold):
    result = assess(*native_case(tmp_path, (temperature, 245.)))
    assert result["status"] == status and result["rotor"]["below_floor"] == cold
    assert result["rotor"]["minimum_K"] == pytest.approx(temperature)
    assert result["stator"]["minimum_K"] == pytest.approx(245.)
    assert result["new_solver_steps"] == 0


@pytest.mark.parametrize("fault", ["wrong_return", "wrong_output", "wrong_donor", "truncated", "one_zone"])
def test_no_pass_on_partial_or_misattributed_pair(tmp_path, fault):
    end, pin, output = native_case(tmp_path)
    if fault == "wrong_return":
        pin = "0" * 64
    elif fault == "wrong_output":
        output[1] = output[0]
    elif fault == "wrong_donor":
        src = tmp_path / "case/initial_1.dat"
        src.write_bytes(src.read_bytes()[:-8] + b"\x01" * 8)
    else:
        wire = tmp_path / "retained/restart_1.dat.blocks"
        if fault == "truncated":
            wire.write_bytes(wire.read_bytes()[:-1])
        else:
            wire.unlink()
    with pytest.raises((ValueError, FileNotFoundError)):
        assess(end, pin, output)
