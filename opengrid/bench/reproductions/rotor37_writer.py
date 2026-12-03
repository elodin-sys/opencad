"""Read the synchronous binary-write samples from the repaired Rotor 37 hardware test."""

import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RUN = ROOT / (
    "results/_spikes/opengrid/_recovery-review/m9-takeover/combined-budget-public-restarts-20261128/"
    "rotor37-short-writer-owner-v2/r37peak-389caabfdc5d4f9d"
)


def verified(name, digest):
    data = (RUN / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Hardware test evidence changed: {name}")
    return json.loads(data)


def read():
    result = verified("scientific-result.json", "1525534b475d531dbf49a5b6689b0dfe02a21305eb05db8ec4acd8290523197f")
    short = verified("preflight25.json", result["preflight25_receipt_sha256"])
    manifest = verified("peak-return/manifest.json", result["candidate_manifest_sha256"])
    observed = verified("peak-return/observer.json", manifest["files"]["observer.json"]["sha256"])
    output = {}
    for length, witness in ((25, short["writer"]), (50, observed["writer"])):
        rows = list(csv.reader(witness["events"].splitlines()))
        if [r[0] for r in rows] != [
            "before_header",
            "after_header",
            "before_collective",
            "after_collective",
            "restart_closed",
        ]:
            raise ValueError("The observer missed a native binary-write boundary.")
        sample = result[f"synchronous_write_{length}"]
        growth = max(int(r[9]) for r in rows) - int(rows[0][9])
        if not (
            witness["attestation"]["ranks"] == 368
            and all((int(r[3]), int(r[4]), int(r[5])) == (sample["rank0_pid"], 368, length - 1) for r in rows)
            and int(rows[0][6]) == 0
            and int(rows[1][6]) == 20
            and int(rows[-1][6]) == result["science_files"]["restart.dat"]["candidate"]["bytes"]
            and growth == sample["peak_growth_through_volume_close_bytes"]
        ):
            raise ValueError("Native field-write identity, file extent or measured memory growth changed.")
        output[f"step_{length}_binary_write_peak_growth_gib"] = growth / 2**30
    for name, pair in result["science_files"].items():
        if not pair["identical"] or pair["candidate"] != pair["stock"]:
            raise ValueError(f"Different scientific output in the healthy comparison: {name}")
        if pair["candidate"]["sha256"] != manifest["files"][name]["sha256"]:
            raise ValueError(f"Wrong native return for {name}")
    if not (
        result["synchronous_writer_engineering_pass"]
        and result["strict_byte_identity_pass"]
        and result["physical_health"]
        and result["history"]["rows_compared"] == 50
    ):
        raise ValueError("The hardware qualification did not pass.")
    return {
        **output,
        "native_ranks": observed["writer"]["attestation"]["ranks"],
        "step_50_total_peak_gib": result["full_rank_resource"]["peak_bytes"] / 2**30,
        "history_columns": result["history"]["columns"],
        "whole_run_memory_qualified": result["full_length_memory_validated"],
    }


if __name__ == "__main__":
    print(json.dumps(read(), indent=2, allow_nan=False))
