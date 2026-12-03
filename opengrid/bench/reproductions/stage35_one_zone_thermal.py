"""Allow an authenticated cold rotor or stator to reject a Stage 35 checkpoint pair early."""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage35_thermal as thermal


def zero_turbulence_bound(path, pin, nfields, points):
    """Compute the greatest possible temperature at each gas state, with nonnegative turbulent energy."""
    minimum = minimum_id = None
    below = 0
    with path.open("rb") as stream:
        digest = hashlib.sha256(stream.read(20 + 33 * nfields))
        for start in range(0, points, thermal.BLOCK_ROWS):
            count = min(points - start, thermal.BLOCK_ROWS)
            chunk = stream.read(count * nfields * 8)
            if len(chunk) != count * nfields * 8:
                raise ValueError("Incomplete checkpoint while checking the temperature bound")
            digest.update(chunk)
            data = np.frombuffer(chunk, dtype="<f8").reshape(count, nfields)
            density = data[:, 3]
            with np.errstate(all="ignore"):
                mom_sq = np.einsum("ij,ij->i", data[:, 4:7], data[:, 4:7])
                upper = (data[:, 7] / density - 0.5 * mom_sq / density**2) * (0.4 / 287.058)
            valid = (density > 0) & np.isfinite(data).all(axis=1) & np.isfinite(upper)
            below += int(np.count_nonzero(valid & (upper < thermal.FLOOR_K)))
            if np.any(valid):
                i = int(np.argmin(np.where(valid, upper, np.inf)))
                if minimum is None or upper[i] < minimum:
                    minimum, minimum_id = float(upper[i]), start + i
        if stream.read(1) or digest.hexdigest() != pin:
            raise ValueError("Checkpoint differs from the selected receipt")
    return {"below_floor_even_at_zero_turbulent_energy": below, "minimum_at_zero_turbulent_energy_K": minimum,
            "minimum_at_zero_turbulent_energy_native_id": minimum_id}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zone", choices=("rotor", "stator"), required=True)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    start = time.monotonic()
    fields = thermal.BASE_FIELDS + (thermal.GRID_VELOCITY if args.zone == "rotor" else ())
    try:
        result = thermal.scan(args.checkpoint, args.sha256, fields)
        result.update(zero_turbulence_bound(args.checkpoint, args.sha256, len(fields), result["points"]))
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "input_error", "detail": str(exc), "release_assessed": False}))
        return 2
    failed = bool(result["invalid_rows"] or result["below_floor"])
    other = "stator" if args.zone == "rotor" else "rotor"
    print(json.dumps({"status": "fail" if failed else "incomplete", "screen": "Stage 35 SST checkpoint temperature",
                      "floor_K": thermal.FLOOR_K, "release_assessed": False, "new_solver_steps": 0,
                      "missing_zones": [other], args.zone: result, "elapsed_seconds": time.monotonic() - start},
                     indent=2, allow_nan=False))
    return 1 if failed else 2


if __name__ == "__main__":
    sys.exit(main())
