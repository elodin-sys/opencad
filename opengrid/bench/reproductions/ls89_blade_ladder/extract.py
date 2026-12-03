"""Capture the already registered public MUR43 arrays, after the original readback verifies them."""
import argparse
import contextlib
import copy
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
METHOD = ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover/failure-reproductions-20261129/ls89/canonical-wall-coordinate"
REPLAY = "3e5b3740ff0e87b84428dd82080c60adf67d712606e5dab7e609e596e9c19123"
ORIGINAL = "4f00e5d60d8764a817d3ecfa3bbe06e693fe74f26baa6d239afe8e271d71fac4"


def checked(path, expected):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Changed registered source {path}")
    return raw


def extract():
    checked(METHOD / "replay.py", REPLAY)
    checked(METHOD / "controls.py", "a27a675945b0f08fb7b7a0aeef3754d397e09900c433e35369ba189543219e8a")
    original = json.loads(checked(METHOD / "mur43-replay.json", ORIGINAL))
    sys.path.insert(0, str(METHOD))
    spec = importlib.util.spec_from_file_location("registered_mur43_ladder", METHOD / "replay.py")
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)

    study = replay.series_resolution.series_study
    blade = replay.adapter.blade_series
    received, coordinates = {}, []

    def capture_study(rows, profiles, **options):
        if received or options != {"expected": 3, "tolerance": 0.05, "formal_order": 2}:
            raise ValueError("Unexpected enrolled calculation")
        received.update(copy.deepcopy(profiles))
        return study(rows, profiles, **options)

    def capture_blade(surface, native, *args):
        result = blade(surface, native, *args)
        coordinates.append(copy.deepcopy(native["blade_coordinate"]))
        return result

    with contextlib.chdir(ROOT), patch.object(sys, "argv", [str(METHOD / "replay.py")]), \
            patch.object(replay.series_resolution, "series_study", capture_study), \
            patch.object(replay.adapter, "blade_series", capture_blade):
        readback = replay.main()
    for key in ("scope", "source_method", "controls_sha", "source_sha", "archive_manifest_sha", "input_hashes",
                "pointwise", "interval_certificate", "production_resolved", "experimental_inputs_read", "flow_solver_calls"):
        if readback[key] != original[key]:
            raise ValueError(f"Repeated attempt 30 disagreed on {key}")
    levels = []
    for earlier, level, coordinate in zip(original["levels"], readback["levels"], coordinates, strict=True):
        if {k: v for k, v in earlier.items() if k != "seconds"} != {k: v for k, v in level.items() if k != "seconds"}:
            raise ValueError("Repeated native level differs")
        label = level["label"]
        prefix = f"sim/cascadeRans/level-{label}/"
        pins = {k.removeprefix(prefix): v for k, v in original["input_hashes"].items() if k.startswith(prefix)}
        levels.append({"label": label, "cells": level["cells"], "mesh_semantic_sha256": level["mesh_semantic_sha"],
                       "case_semantic_sha256": level["case_semantic_sha"], "native_coordinate": coordinate,
                       "ordinate_sha256": level["ordinate_sha256"], "inputs": pins, "profile": received[label]})
    return {"case": "ls-89", "condition": "MUR43", "quantity": "isentropic_mach", "levels": levels,
            "archive_manifest_sha256": original["archive_manifest_sha"], "readback_sha256": ORIGINAL,
            "source_sha256": readback["source_sha"], "ordinary_adapter_at_extraction_sha256": replay.file_sha(Path(replay.baseline.__file__)),
            "recorded": {"pointwise": original["pointwise"], "interval_certificate": original["interval_certificate"]}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    payload = json.dumps(extract(), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    with args.out.open("xb") as output:
        output.write(gzip.compress(payload, mtime=0))
    print(hashlib.sha256(payload).hexdigest())
