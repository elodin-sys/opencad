"""Replay the real Stage 35 pressure decisions without starting MPI or a CFD solver."""

from __future__ import annotations

import argparse
import ast
import contextlib
import copy
import csv
import gzip
import hashlib
import io
import json
import os
import re
import runpy
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ORIGINAL_ARCHIVE = "963075cd34df962da2030e6afe5a0522729ae54a3ad284fbd1a7b3aa07ba89b4"
BEFORE = "67c92266adec0207d0032f8752340556932d1230a7897bb692bff62fa1215f31"
# These checkout editions reproduced both recorded decks and passed all three controller decisions.
DEPLOYED = {
    "857219442416b80f94764e2f9c6c455fdb41353fac97cc076f6e71c02a71fbcd",
    "95b56367ebabf7814455112bcbafbb2138afa821dbbcc8959eb8ea872d029487",
    "d76968310257717eca8f6dac59eee9e5500c029aa2de94e64799d6c0cd262601",
    "dcc4fb5504a7e9f36e41dcf0fc2edec7f9bab88ccaef61e4c3005604cea646e0",
    "d690d1fad2c837e59ea82266fb691081b7b8638877ec9f779eb44ec202032dea",
    "af59b6f4fefe952db92143722b850d78f8bcb0339644734798bba308e3433f06",
    "d89ea5447c7664a7dee06b49c2112a4a178ba400fed2dd339de7845f261d7166",
    "07ae4b5bc5796026519ce9a27d2522c1cf1b3e4906a3b648613e3c1e2e3a7616",
    "f36a0c165edd353a4ad3aefb7372554ecd8633e844926aaf721c18f4a0b6839c",
    "4e0bb84b0206b56c5b89bcaef77607e05659e6949fff865a91af23786b5193e2",
    "fc98f06599614da3f39c055918f42061c11aac3addb5fee507e8eeecdaf7c7f1",
}
AFTER = "5c8f48f56eba0c23b2646f978102a28abea2164bea00b3ac3e255584a849e8a8"
FIXTURE = "0b10c58b9179d43a3484fbb678f618c38c6f12dfb4049095b1cc90d57b2ab12c"
PATCH = "71efd06d486ab937f2b8b7136f20dd5498cc45278fd72f2fa499a0b7d472f448"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def checked(path, expected):
    raw = path.read_bytes()
    if digest(raw) != expected:
        raise ValueError(f"Source changed: {path}")
    return raw


def fixture_restart(zone, iteration):
    """Small, distinguishable structural substitutes. The driver does no field physics."""
    points = zone + 1
    return (
        struct.pack("<5i", 535532, 1, points, 0, 0)
        + b"Fixture".ljust(33, b"\0")
        + struct.pack("<" + "d" * points, *([float(iteration)] * points))
    )


def driver_pair(directory, *, archived=False, checkout_sha256=None, prepared_driver=None):
    if archived and checkout_sha256 is not None:
        raise ValueError("Select one driver edition.")
    stock = directory / "original.py"
    fixed = directory / "fixed.py"
    original = gzip.decompress(checked(HERE / "public-stage35-original-drive.py.gz", ORIGINAL_ARCHIVE))
    if digest(original) != BEFORE:
        raise ValueError("The original Stage 35 driver differs.")
    stock.write_bytes(original)
    diff = HERE / "pressure-search-recovery.patch"
    checked(diff, PATCH)

    if prepared_driver is not None:
        if archived or checkout_sha256 is not None:
            raise ValueError("Select one driver edition.")
        fixed.write_bytes(prepared_driver)
        return stock, fixed, "prepared guest"

    if not archived:
        source = ROOT / "src/opencad/sim/su2.py"
        (node,) = (
            s.value
            for s in ast.parse(source.read_bytes()).body
            if isinstance(s, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "DRIVER" for t in s.targets)
        )
        driver = ast.literal_eval(node).encode()
        pin = digest(driver)
        if checkout_sha256 is not None:
            if not re.fullmatch("[0-9a-f]{64}", checkout_sha256) or pin != checkout_sha256:
                raise ValueError(f"Checkout driver digest differs from the supplied SHA-256. Actual digest {pin}.")
            fixed.write_bytes(driver)
            return stock, fixed, "pinned candidate checkout"
        if pin in DEPLOYED or pin == AFTER:
            fixed.write_bytes(driver)
            return stock, fixed, "current checkout"
        if pin != BEFORE:
            raise ValueError("Unrecognized checkout driver. Use --checkout-sha256 with the candidate digest or --archived for the historical edition.")

    subprocess.run(["patch", "-s", "-F", "0", "-o", str(fixed), str(stock), str(diff)],
                   check=True, capture_output=True, timeout=5)
    checked(fixed, AFTER)
    return stock, fixed, "archived source and recovery patch"


class NextRequest(Exception):
    """The exact control boundary after exhausting the two measured returns."""


class Completed:
    returncode = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def wait(self, timeout=None):
        return self.returncode


def replay(driver, fixture, root, target, budget):
    source, case = root / "source", root / "peak"
    source.mkdir(parents=True)
    case.mkdir()
    settings = copy.deepcopy(fixture["study_configuration"])
    case_settings = settings["cases"][1]
    case_settings["target"] = target
    case_settings["max_steps"] = budget
    (root / "cases.json").write_text(json.dumps(settings))
    (case / "warm.cfg").write_text(fixture["warm_cfg"])
    for name, contents in fixture["zone_configs"].items():
        (case / name).write_text(contents)
    for zone in (0, 1):
        (source / f"restart_{zone}.dat").write_bytes(fixture_restart(zone, 0))
    requests = []

    def substitute(argv, **kwargs):
        if argv[:4] != ["mpirun", "-np", "8", "SU2_CFD"] or len(argv) != 5 or kwargs["cwd"] != "peak":
            raise RuntimeError(f"Unexpected process request: {argv}")
        cfg = (case / argv[-1]).read_bytes()
        match = re.search(rb"outlet, STATIC_PRESSURE_1D, ([0-9.]+),", cfg)
        count = re.search(rb"^OUTER_ITER= ([0-9]+)$", cfg, re.MULTILINE)
        request = {
            "config": argv[-1],
            "pressure_pa": float(match[1]),
            "updates": int(count[1]),
            "deck_sha256": digest(cfg),
        }
        index = len(requests)
        requests.append(request)
        if index == len(fixture["passes"]):
            raise NextRequest
        observed = fixture["passes"][index]
        if request["config"] != "step.cfg" or request["deck_sha256"] != observed["exact_deck_sha256"]:
            raise ValueError("The driver requested a different input than the native measurement.")
        with (case / "step.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(observed["columns"])
            writer.writerows(observed["rows"])
        for zone in (0, 1):
            (case / f"restart_{zone}.dat").write_bytes(fixture_restart(zone, index + 1))
        return Completed()

    with (
        contextlib.chdir(root),
        contextlib.redirect_stdout(io.StringIO()),
        patch.dict(os.environ, {"OPENCAD_RANKS": "8"}),
        patch.object(subprocess, "Popen", substitute),
    ):
        try:
            runpy.run_path(str(driver), run_name="__main__")
        except NextRequest:
            pass
    if len(requests) < len(fixture["passes"]):
        raise ValueError("Incomplete native replay")
    search = json.loads((case / "search.json").read_text())
    done = json.loads((case / "done.json").read_text()) if (case / "done.json").is_file() else {}
    recovery = None
    if ref := search.get("restart_manifest"):
        manifest_path = case / ref["path"]
        assert manifest_path.resolve().is_relative_to(case.resolve())
        raw = checked(manifest_path, ref["sha256"])
        manifest = json.loads(raw)
        selection = manifest["selection_index"]
        assert 0 <= selection < len(search["steps"])
        assert manifest["role"] == "search_restart_only" and manifest["measurement"] == search["steps"][selection]
        names = set(manifest["files"])
        assert {"step.cfg", "step.csv", "restart_0.dat", "restart_1.dat"} <= names
        for name, record in manifest["files"].items():
            assert Path(name).name == name
            data = checked(manifest_path.parent / name, record["sha256"])
            assert len(data) == record["bytes"]
        recovery = {"selection": selection, "pressure_pa": manifest["commanded_pressure_pa"], "verified_files": sorted(names)}
    return {
        "retained_structural_fixture": recovery,
        "observed_native_requests": requests[:2],
        "next": requests[2:],
        "case_code": done.get("code"),
        "reason": search.get("reason"),
        "last_tested_pa": search["steps"][-1]["p"],
        "measured_annulus_flow_kg_s": search["steps"][-1]["mass_flow"] * fixture["target_scale"],
        "remaining_proposal_pa": search.get("pending_pressure_pa"),
    }


def check(*, archived=False, checkout_sha256=None, prepared_driver=None):
    if not __debug__:
        raise RuntimeError("Run this replay with Python assertions enabled.")
    start = time.monotonic()
    fixture = json.loads(gzip.decompress(checked(HERE / "public-stage35-search.json.gz", FIXTURE)))
    measured_target = fixture["public_annulus_target_kg_s"] / fixture["target_scale"]
    healthy_target = fixture["study_configuration"]["cases"][1]["target"]
    with tempfile.TemporaryDirectory(prefix="opengrid-search-replay-") as td:
        root = Path(td)
        stock, fixed, source = driver_pair(root, archived=archived, checkout_sha256=checkout_sha256, prepared_driver=prepared_driver)
        fixed_digest = digest(fixed.read_bytes())
        tests = {}
        for name, target, budget in (
            ("exhausted", measured_target, 1),
            ("healthy", healthy_target, 1),
            ("has_search_budget", measured_target, 14),
        ):
            tests[name] = {
                label: replay(driver, fixture, root / name / label, target, budget)
                for label, driver in (("original", stock), ("fixed", fixed))
            }
        boundary = None
        if not archived:
            boundary_check = runpy.run_path(str(HERE / "stage35_nearstall/search_boundary.py"))["check"]
            boundary = boundary_check(fixed, root / "numerical-boundary", fixture_restart)
    before, after = tests["exhausted"].values()
    assert before["observed_native_requests"] == after["observed_native_requests"]
    assert len(before["next"]) == 1 and before["next"][0]["config"] == "run.cfg"
    assert before["next"][0]["updates"] == 8000 and before["next"][0]["pressure_pa"] != before["last_tested_pa"]
    stopped = (
        after["next"] == []
        and after["reason"] == "pressure_search_exhausted"
        and after["case_code"] == 5
        and after["retained_structural_fixture"] is not None
        and after["remaining_proposal_pa"] == before["next"][0]["pressure_pa"]
    )
    healthy = {}
    for name, config in (("healthy", "run.cfg"), ("has_search_budget", "step.cfg")):
        a, b = tests[name].values()
        assert len(a["next"]) == 1 and a["next"][0]["config"] == config
        healthy[name] = a == b
    return {
        "test": "stage35-pressure-search",
        "original_failure_reproduced": True,
        "targeted_fix_passed": stopped and all(healthy.values()) and (archived or boundary["passed"]),
        "numerical_boundary": boundary,
        "stopped_untested_final": stopped,
        "control_results": healthy,
        "fixed_driver_source": source,
        "fixed_driver_sha256": fixed_digest,
        "healthy_controls": sum(healthy.values()),
        "native_processes_launched": 0,
        "wall_s": time.monotonic() - start,
        "tests": tests,
    }


def check_prepared(packet_path, packet_sha256):
    """Replay the exact guest program named in the independently pinned job inputs."""
    packet = json.loads(checked(Path(packet_path), packet_sha256))
    if packet.get("schema") != "stage35.d133.prepared-slot/1":
        raise ValueError("Unknown prepared Stage 35 job schema.")
    directory = Path(packet["case_root"])
    if not directory.is_absolute():
        raise ValueError("The prepared job needs an absolute case directory.")
    files = packet["regular_input_files"]
    driver = checked(directory / "drive.py", files["drive.py"])
    imports_recorder = any(
        isinstance(node, ast.ImportFrom) and node.module == "su2_checkpoints"
        for node in ast.walk(ast.parse(driver))
    )
    if imports_recorder and "su2_checkpoints.py" not in files:
        raise ValueError("Prepared checkpoint recorder missing from the signed file inventory.")
    with tempfile.TemporaryDirectory(prefix="opengrid-search-modules-") as work:
        # The opt-in checkpoint guest imports its sibling even when a case does not request capture.
        if "su2_checkpoints.py" in files:
            helper = checked(directory / "su2_checkpoints.py", files["su2_checkpoints.py"])
            (Path(work) / "su2_checkpoints.py").write_bytes(helper)
        with patch.dict(sys.modules), patch.object(sys, "path", [work, *sys.path]):
            sys.modules.pop("su2_checkpoints", None)
            result = check(prepared_driver=driver)
    return {**result, "prepared_receipt_sha256": packet_sha256, "checkpoint_recorder_sha256": files.get("su2_checkpoints.py")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    edition = parser.add_mutually_exclusive_group()
    edition.add_argument("--archived", action="store_true", help="Replay the pinned original and recovery patch.")
    edition.add_argument("--checkout-sha256", help="Test the actual checkout driver with this exact SHA-256.")
    edition.add_argument("--prepared", type=Path, help="Test drive.py from this prepared Stage 35 job receipt.")
    edition.add_argument("--rotor-arrival", action="store_true", help="Compare the rotor response on the public pressure ramp.")
    parser.add_argument("--hold-history", type=Path, help="Native 8-rank constant-pressure run.csv for --rotor-arrival.")
    parser.add_argument("--rise-history", type=Path, help="Matched raised-pressure run.csv for --rotor-arrival.")
    parser.add_argument("--prepared-sha256", help="Independent SHA-256 of that prepared job receipt.")
    args = parser.parse_args()
    if bool(args.prepared) != bool(args.prepared_sha256):
        parser.error("--prepared and --prepared-sha256 are required together")
    if (args.hold_history or args.rise_history) and not args.rotor_arrival:
        parser.error("--hold-history and --rise-history require --rotor-arrival")
    try:
        if args.rotor_arrival:
            result = runpy.run_path(str(HERE / "stage35_pressure_arrival.py"))["check"](args.hold_history, args.rise_history)
            print(json.dumps(result, indent=2, allow_nan=False))
            raise SystemExit(0 if result["rotor_response_detected"] else 1)
        if args.prepared:
            result = check_prepared(args.prepared, args.prepared_sha256)
        else:
            result = check(archived=args.archived, checkout_sha256=args.checkout_sha256)
    except (AssertionError, ImportError, KeyError, ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"Cannot replay the recorded solver responses: {exc}\n")
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result["targeted_fix_passed"] else 1)
