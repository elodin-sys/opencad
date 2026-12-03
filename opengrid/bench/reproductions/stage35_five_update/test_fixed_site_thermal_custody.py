"""Whole-zone native restart health and authenticated streaming behavior."""

import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import fixed_site_custody as custody
from stage35_five_update import measure


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, payload):
    data = json.dumps(payload).encode()
    path.write_bytes(data)
    return digest(data)


def stator_return(directory, rows, *, reported_digest=None):
    directory.mkdir()
    kept = directory / "retained"
    kept.mkdir()
    names = measure.stage35_thermal.BASE_FIELDS
    count = len(rows)
    header = struct.pack("<5i", 535532, len(names), count, 0, 0)
    header += b"".join(name.encode().ljust(33, b"\0") for name in names)
    donor = directory / "initial_1.dat"
    donor.write_bytes(header + rows.tobytes())
    initial = measure.native(donor, names, count)
    raw = donor.read_bytes()
    # Multiple frames deliver partial headers and divide the row containing the minimum.
    wire = bytearray()
    for start in range(0, len(raw), 157):
        chunk = raw[start:start + 157]
        compressed = zlib.compress(chunk)
        wire.extend(struct.pack("<II", len(chunk), len(compressed)) + compressed)
    (kept / "stator.blocks").write_bytes(wire)
    pin = reported_digest or digest(raw)
    emitted = {"size": len(raw), "sha256": pin}
    encoded = emitted | {"encoding": "zlib", "reference": None, "path": "stator.blocks", "encoded_sha256": digest(wire)}
    issue = write(directory / "issue.json", {"epoch": "test"})
    guest = write(directory / "guest-receipt.json", {"epoch": "test", "files": {"restart_1.dat": emitted}})
    receipt = write(directory / "custody.json", {"files": {"restart_1.dat": encoded}, "original_guest_receipt_sha256": guest})
    write(directory / "exit.json", {"guest": 0, "container": 0, "stop": None, "issue_sha256": issue, "custody_sha256": receipt})
    return pin, donor, initial


def field():
    rows = np.zeros((8, 10), dtype="<f8")
    rows[:, 0] = np.arange(len(rows))
    rows[:, 3] = 1
    rows[:, 7] = np.array([305, 80, 305, 94, -5, 307, 94, 306]) * (287.058 / 0.4)
    rows[:, 9] = 2
    rows[2, 7] = np.nan
    rows[3, 9] = 0
    rows[5, 9] = np.inf
    rows[7, 3] = 0
    return rows


def test_stator_stream_scans_unselected_rows_and_preserves_requested_order(tmp_path):
    run = tmp_path / "run"
    rows = field()
    pin, donor, initial = stator_return(run, rows)
    ids = np.array([6, 0, 6])
    thermal = {}
    selected = custody.read_rows(run, pin, donor, initial, ids, zone=1, thermal=thermal)
    np.testing.assert_array_equal(selected, rows[ids])
    assert thermal == {"sha256": pin, "points": 8, "finite_rows": 6, "invalid_rows": 4, "invalid_sst_rows": 2,
                       "below_floor": 4, "minimum_K": pytest.approx(-5), "minimum_native_id": 4}
    assert custody.read_rows(run, pin, donor, initial, [], zone=1).shape == (0, 10)


def test_failed_digest_does_not_publish_partial_thermal_results(tmp_path):
    run = tmp_path / "run"
    pin, donor, initial = stator_return(run, field(), reported_digest="a" * 64)
    thermal = {}
    with pytest.raises(ValueError, match="digest mismatch"):
        custody.read_rows(run, pin, donor, initial, [], zone=1, thermal=thermal)
    assert thermal == {}
    with pytest.raises(ValueError, match="receiver IDs"):
        custody.read_rows(run, pin, donor, initial, [len(initial)], zone=1)
    with pytest.raises(ValueError, match="restart zone"):
        custody.read_rows(run, pin, donor, initial, [], zone=-1)
