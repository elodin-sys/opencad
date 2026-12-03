"""Compare the saved short native runs that expose a mixed two-zone restart."""

import csv
import hashlib
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RUNS = ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover/combined-budget-public-restarts-20261128"
OLD = RUNS / "stage35-public-short-divergence/capture"
FIXED = OLD.parent / "carry-fix/native-final"


def checked(path, pin):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin:
        raise ValueError(f"Native restart evidence changed: {path}")
    return data


def read():
    old = json.loads(checked(OLD / "result.json", "6d9cd47a6f7107d734da7df01811a6938c80c2e84fd93e95f047e53f96089a43"))
    fixed = json.loads(
        checked(FIXED / "native.json", "a824dfce89820dd7e97f505d67ff85b122291097baf32493e6c81fade264ec47")
    )
    seed = {f"initial_{i}.dat": zone["sha256"] for i, zone in enumerate(old["zones"])}
    if not (
        old["release_carry_accepted_partial"]
        and old["release_has_accepted_mixed"]
        and fixed["partial"]["native_launches"] == 0
        and fixed["partial"]["preserved"] == seed
    ):
        raise ValueError("The old partial transfer or the candidate's pre-launch refusal did not reproduce.")
    tables = {}
    for name, dirname in (("exact", "paired3"), ("repeat", "replay3"), ("mixed", "mixed3"), ("advance", "advance2")):
        arm = old[name]
        tables[name] = {}
        for filename, pin in arm["tables"].items():
            data = checked(OLD / dirname / filename, pin)
            tables[name][filename] = list(csv.reader(io.StringIO(data.decode())))
            if name != "mixed":
                checked(FIXED / dirname / filename, pin)
        for zone, value in enumerate(arm["terminal"]):
            filename = f"terminal_{zone}.dat"
            checked(OLD / dirname / filename, value["sha256"])
            if name != "mixed" and fixed["runs"][dirname]["terminal"][filename] != value["sha256"]:
                raise ValueError(f"Healthy terminal restart changed in {dirname}/{filename}.")
    first_row = {}
    for filename, reference in tables["exact"].items():
        other = tables["mixed"][filename]
        if tables["repeat"][filename] != reference or other[0] != reference[0]:
            raise ValueError(f"Healthy repeat or table columns changed: {filename}")
        first_row[filename] = sum(float(a) != float(b) for a, b in zip(reference[1], other[1], strict=True))
    single = fixed["runs"]["one-zone"]
    checked(FIXED / "one-zone/history.csv", single["history"]["history.csv"])
    if (
        first_row != {"run.csv": 48, "history_0.csv": 5, "history_1.csv": 6}
        or single["code"] != 0
        or single["rows"] != 2
    ):
        raise ValueError("The mixed-state error or the healthy single-zone case did not reproduce.")
    return {
        "first_row_changed_columns": first_row,
        "partial_input_native_launches_after_fix": fixed["partial"]["native_launches"],
        "original_four_native_runs_seconds": old["wall_s"],
        "repaired_four_native_runs_seconds": fixed["wall_s"],
        "validated_against_historical_near_stall_crash": False,
    }


if __name__ == "__main__":
    print(json.dumps(read(), indent=2, allow_nan=False))
