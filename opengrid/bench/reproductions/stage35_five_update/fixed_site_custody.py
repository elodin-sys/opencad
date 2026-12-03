"""Check the original native restart bytes while retaining only the requested receiver rows."""

import hashlib
import struct
import zlib

import numpy as np
from stage35_five_update import check


def blocks(stream, reference):
    while header := stream.read(8):
        check.need(len(header) == 8, "Truncated compressed rotor header")
        size, compressed = struct.unpack("<II", header)
        check.need(0 < size <= 512 * 1024 and 0 < compressed < 1024 * 1024, "Invalid compressed rotor block lengths")
        encoded = stream.read(compressed)
        inflater = zlib.decompressobj()
        try:
            plane = inflater.decompress(encoded, size + 1)
        except zlib.error as exc:
            raise ValueError("Invalid compressed native rotor") from exc
        check.need(
            len(encoded) == compressed and inflater.eof and not inflater.unused_data and len(plane) == size,
            "Compressed rotor block failed verification",
        )
        if reference is None:
            yield plane
            continue
        seed = reference.read(size)
        check.need(len(seed) == size, "Truncated XOR donor field")
        xor = bytearray(size)
        pos = 0
        for i in range(8):
            n = len(range(i, size, 8))
            xor[i::8] = plane[pos : pos + n]
            pos += n
        yield np.bitwise_xor(np.frombuffer(xor, dtype=np.uint8), np.frombuffer(seed, dtype=np.uint8)).tobytes()


def update_thermal(report, rows, start):
    """Accumulate a block of a native Stage 35 SST field using its absolute gas momentum."""
    rho, k, omega = rows[:, 3], rows[:, 8], rows[:, 9]
    with np.errstate(all="ignore"):
        momentum_sq = np.einsum("ij,ij->i", rows[:, 4:7], rows[:, 4:7])
        temperature = (rows[:, 7] / rho - 0.5 * momentum_sq / rho**2 - k) * (0.4 / 287.058)
        pressure = rho * 287.058 * temperature
    finite = np.isfinite(rows).all(axis=1)
    measurable = np.isfinite(temperature) & np.isfinite(rho) & (rho > 0)
    valid = finite & measurable & np.isfinite(pressure) & (pressure > 0)
    report["points"] += len(rows)
    report["finite_rows"] += int(np.count_nonzero(finite))
    report["invalid_rows"] += int(np.count_nonzero(~valid))
    report["invalid_sst_rows"] += int(np.count_nonzero(~np.isfinite(k) | ~np.isfinite(omega) | (k < 0) | (omega <= 0)))
    report["below_floor"] += int(np.count_nonzero(measurable & (temperature < check.FLOOR_K)))
    if measurable.any():
        i = int(np.argmin(np.where(measurable, temperature, np.inf)))
        if report["minimum_K"] is None or temperature[i] < report["minimum_K"]:
            report["minimum_K"] = float(temperature[i])
            report["minimum_native_id"] = start + i


def read_rows(run, pin, initial_file, initial, point_ids, *, zone=0, thermal=None):
    """Return selected rows and optionally publish a whole-zone census after authenticating the stream."""
    check.need(type(zone) is int and zone in (0, 1), "Invalid native restart zone")
    name = f"restart_{zone}.dat"
    zone_name = ("rotor", "stator")[zone]
    donor = f"initial_{zone}.dat"
    point_ids = np.asarray(point_ids)
    check.need(
        point_ids.ndim == 1 and (not point_ids.size or (
            np.issubdtype(point_ids.dtype, np.integer) and np.all((point_ids >= 0) & (point_ids < len(initial)))
        )), "Invalid native receiver IDs",
    )
    point_ids = point_ids.astype(np.intp, copy=False)
    census = {
        "sha256": pin, "points": 0, "finite_rows": 0, "invalid_rows": 0, "invalid_sst_rows": 0,
        "below_floor": 0, "minimum_K": None, "minimum_native_id": None,
    }
    issue = check.read_json(run / "issue.json")
    end = check.read_json(run / "exit.json")
    check.checked(run / "issue.json", end["issue_sha256"])
    check.need(end["guest"] == end["container"] == 0 and end["stop"] is None, "Incomplete native custody")
    custody = check.read_json(check.checked(run / "custody.json", end["custody_sha256"]))
    guest = check.read_json(check.checked(run / "guest-receipt.json", custody["original_guest_receipt_sha256"]))
    file = custody["files"][name]
    check.need(
        guest["epoch"] == issue["epoch"]
        and guest["files"][name]["sha256"] == file["sha256"] == pin
        and file["size"] == guest["files"][name]["size"] == initial_file.stat().st_size
        and (file["encoding"], file["reference"]) in (("xor-byte-planes-zlib", donor), ("zlib", None)),
        f"Wrong native {zone_name} or reference in lossless custody",
    )
    path = check.checked(run / "retained" / file["path"], file["encoded_sha256"])
    stride = initial.shape[1] * 8
    retained = np.empty((len(point_ids), initial.shape[1]), dtype="<f8")
    digest = hashlib.sha256()
    length = 0
    start = 0
    tail = b""
    with path.open("rb") as stream, initial_file.open("rb") as seed:
        expected_header = seed.read(initial.offset)
        seed.seek(0)
        for raw in blocks(stream, seed if file["reference"] else None):
            digest.update(raw)
            if length < len(expected_header):
                # Native magic, variable/point counts and variable names identify the layout.
                # The two other start-header integers are solver metadata.
                n = min(len(expected_header) - length, len(raw))
                expect = expected_header[length : length + n]
                for a, b in ((0, 12), (20, len(expected_header))):
                    left = max(length, a)
                    right = min(length + n, b)
                    if left < right:
                        check.need(
                            raw[left - length : right - length] == expect[left - length : right - length],
                            "Wrong native restart header",
                        )
                body = raw[n:]
            else:
                body = raw
            length += len(raw)
            buf = tail + body
            n = len(buf) // stride
            stop = start + n
            if n:
                check.need(stop <= len(initial), "Oversized decoded restart")
                rows = np.frombuffer(buf, dtype="<f8", count=n * initial.shape[1]).reshape(n, -1)
                check.need(
                    np.array_equal(rows[:, :3], initial[start:stop, :3]),
                    f"Returned {zone_name} field has different native coordinates",
                )
                if thermal is not None:
                    update_thermal(census, rows, start)
                select = (point_ids >= start) & (point_ids < stop)
                retained[select] = rows[point_ids[select] - start]
            tail = buf[n * stride :]
            start = stop
    check.need(
        length == file["size"] and not tail and start == len(initial) and digest.hexdigest() == pin,
        f"Decoded native {zone_name} length or digest mismatch",
    )
    if thermal is not None:
        thermal.update(census)
    return retained
