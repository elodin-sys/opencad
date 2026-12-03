"""Read pinned native histories for constant- and changing-pressure restart controls."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check import compare

ARMS = ("constant_pressure", "changing_pressure")
ERRORS = (OSError, ValueError, csv.Error)


def pinned(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch for {path.name}")
    return data


def native_history(directory, source):
    if (not isinstance(source, dict) or set(source) != {"path", "sha256"}
            or not isinstance(source["path"], str) or not source["path"]):
        raise ValueError("A native CSV needs its path and SHA-256")
    return pinned(directory / source["path"], source["sha256"]).decode()


def evaluate(path, digest):
    spec = json.loads(pinned(path, digest))
    if (not isinstance(spec, dict) or set(spec) != {"first_update", "updates", "arms"}
            or not isinstance(spec["arms"], dict) or set(spec["arms"]) != set(ARMS)
            or any(type(spec[k]) is not int or spec[k] < 1 for k in ("first_update", "updates"))):
        raise ValueError("Supply two pressure arms, a positive restart index and a positive update count")
    results = {}
    for name in ARMS:
        arm = spec["arms"][name]
        try:
            if (not isinstance(arm, dict) or set(arm) != {"reference", "segments"}
                    or not isinstance(arm["segments"], list) or not arm["segments"]):
                raise ValueError("Each arm needs its uninterrupted history and ordered restart segments")
            reference = native_history(path.parent, arm["reference"])
            segments = [native_history(path.parent, s) for s in arm["segments"]]
            evidence = compare(reference, segments, spec["first_update"], spec["updates"])
            results[name] = {"status": "passed" if evidence["matched"] else "failed", **evidence}
        except ERRORS as exc:
            results[name] = {"status": "unavailable", "reason": str(exc)}
    states = {r["status"] for r in results.values()}
    code = 2 if "unavailable" in states else int("failed" in states)
    return code, {"comparison_sha256": digest, "arms": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparison", type=Path, required=True)
    parser.add_argument("--comparison-sha256", required=True)
    args = parser.parse_args()
    try:
        code, result = evaluate(args.comparison, args.comparison_sha256)
    except ERRORS as exc:
        code, result = 2, {"status": "unavailable", "reason": str(exc)}
    print(json.dumps(result, allow_nan=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
