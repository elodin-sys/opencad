"""Check both native Stage 35 SST restart zones against the observed 100 K thermal screen."""

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import time
from pathlib import Path

import numpy as np

BASE_FIELDS = ("x", "y", "z", "Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy", "Turb_Kin_Energy", "Omega")
GRID_VELOCITY = ("Grid_Velocity_x", "Grid_Velocity_y", "Grid_Velocity_z")
BLOCK_ROWS = 32768
FLOOR_K = 100.0


def scan(path, expected_sha, fields):
    if not re.fullmatch("[0-9a-f]{64}", expected_sha):
        raise ValueError("Expected a SHA-256 digest for " + str(path))
    digest = hashlib.sha256()
    minimum = None
    min_id = None
    below = invalid = 0
    with path.open("rb") as stream:
        descriptor = os.fstat(stream.fileno())
        header = stream.read(20)
        if len(header) != 20:
            raise ValueError("Missing SU2 binary header at " + str(path))
        magic, nvar, count, _, _ = struct.unpack("<5i", header)
        if (magic, nvar) != (535532, len(fields)) or count < 1:
            raise ValueError("Unexpected SU2 zone or empty checkpoint at " + str(path))
        names = stream.read(33 * nvar)
        actual = tuple(names[i : i + 33].split(b"\0")[0].decode("ascii") for i in range(0, len(names), 33))
        if actual != fields or descriptor.st_size != 20 + 33 * nvar + 8 * nvar * count:
            raise ValueError("Changed field roster or incomplete point data at " + str(path))
        digest.update(header + names)
        for start in range(0, count, BLOCK_ROWS):
            n = min(count - start, BLOCK_ROWS)
            raw = stream.read(n * nvar * 8)
            if len(raw) != n * nvar * 8:
                raise ValueError("Checkpoint changed while reading " + str(path))
            digest.update(raw)
            block = np.frombuffer(raw, dtype="<f8").reshape(n, nvar)
            rho = block[:, 3]
            with np.errstate(all="ignore"):
                momentum_sq = np.einsum("ij,ij->i", block[:, 4:7], block[:, 4:7])
                internal = block[:, 7] / rho - 0.5 * momentum_sq / rho**2 - block[:, 8]
                temperature = internal * (0.4 / 287.058)
            usable = np.all(np.isfinite(block), axis=1) & (rho > 0) & np.isfinite(temperature)
            invalid += int((~usable).sum())
            below += int(np.count_nonzero(usable & (temperature < FLOOR_K)))
            if np.any(usable):
                index = int(np.argmin(np.where(usable, temperature, np.inf)))
                value = float(temperature[index])
                if minimum is None or value < minimum:
                    minimum, min_id = value, start + index
        after = os.fstat(stream.fileno())
        if (descriptor.st_size, descriptor.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("Checkpoint was updated during inspection at " + str(path))
    if digest.hexdigest() != expected_sha:
        raise ValueError("Checkpoint differs from its supplied receipt at " + str(path))
    return {
        "sha256": expected_sha,
        "points": count,
        "invalid_rows": invalid,
        "below_floor": below,
        "minimum_K": minimum,
        "minimum_native_id": min_id,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rotor", type=Path)
    parser.add_argument("stator", type=Path)
    parser.add_argument(
        "--sha256",
        nargs=2,
        metavar=("ROTOR_SHA", "STATOR_SHA"),
        required=True,
        help="The two digests recorded for the same saved solver step.",
    )
    args = parser.parse_args()
    began = time.monotonic()
    try:
        rotor = scan(args.rotor, args.sha256[0], BASE_FIELDS + GRID_VELOCITY)
        stator = scan(args.stator, args.sha256[1], BASE_FIELDS)
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "input_error", "detail": str(exc), "release_assessed": False}))
        return 2
    passed = all(zone["below_floor"] == zone["invalid_rows"] == 0 for zone in (rotor, stator))
    print(
        json.dumps(
            {
                "status": "pass" if passed else "fail",
                "screen": "Stage 35 SST checkpoint temperature",
                "floor_K": FLOOR_K,
                "release_assessed": False,
                "new_solver_steps": 0,
                "rotor": rotor,
                "stator": stator,
                "elapsed_seconds": time.monotonic() - began,
            },
            indent=2,
            allow_nan=False,
        )
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
