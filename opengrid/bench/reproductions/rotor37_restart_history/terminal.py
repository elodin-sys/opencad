"""Replay the original Rotor 37 peak's final convergence checks on its native terminal windows."""
import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path


FIXTURE = Path(__file__).with_name("terminal-windows.json.gz")
FIXTURE_SHA256 = "1b61f81b6761b54d256eff64d7c4d136439df418a3ff09fba5e8bdda802d18c9"


def load_fixture(path=FIXTURE):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA256:
        raise ValueError("Rotor 37 peak windows do not match the recorded extract")
    return json.loads(gzip.decompress(raw))["levels"]


def check(level):
    """Report every failed channel without treating a prior scheduled pass as the final result."""
    policy = level["policy"]
    offset = level["first_saved_row_index"]
    n = level["native_rows"]
    residual = level["residual"]
    w = policy["window"]
    first = max(policy["start"], 2*w)
    last = first + ((n - first) // policy["every"]) * policy["every"]
    start = last - (policy["hits"] - 1) * policy["every"]
    ends = list(range(start, last + 1, policy["every"]))
    if ends[-1] != n:
        ends.append(n)
    if start - offset < 2*w or len(residual) + offset != n:
        raise ValueError("missing native rows for a terminal window")
    prefix = level["omitted_prefix_peak"]
    inherited = level["reference_peak"]
    checks = []
    for end in ends:
        i = end - offset
        peak = max(inherited, max(residual[:i]))
        if prefix is not None:
            peak = max(peak, prefix)
        drop = peak - math.fsum(residual[i-w:i]) / w
        failed = [] if drop >= policy["drop"] else ["density_residual"]
        for name, values in level["physical"].items():
            earlier, latest = values[i-2*w:i-w], values[i-w:i]
            if len(earlier) != w or len(latest) != w:
                raise ValueError(f"missing native {name} window")
            before, mean = math.fsum(earlier)/w, math.fsum(latest)/w
            sd = math.sqrt(math.fsum((v - mean)**2 for v in latest)/w)
            limit = max(policy["bounds"][name]*w/1000, policy["noise"]*sd)
            if abs(mean - before) >= limit:
                failed.append(name)
        checks.append({"rows": end, "residual_drop_decades": drop, "failed": failed})
    return {"status": "FAIL" if any(c["failed"] for c in checks) else "PASS",
            "native_rows": n, "native_history_sha256": level["history_sha256"],
            "density_drop_required": policy["drop"], "reference_origin": level["reference_origin"],
            "checks": checks}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--level", choices=("coarse", "fine"), required=True)
    args = parser.parse_args(argv)
    result = check(load_fixture()[args.level])
    print(json.dumps(result, indent=2))
    return int(result["status"] == "FAIL")


if __name__ == "__main__":
    raise SystemExit(main())
