"""Run archived experiments with the exact OpenCAD sources that produced their results."""

import argparse
import gzip
import hashlib
import importlib
import importlib.util
import itertools
import json
import runpy
import subprocess
import sys
from pathlib import Path

def d133_archive_root(checkout):
    """Find the retained, hash-verified evidence in this checkout or its primary worktree."""
    receipt = Path("results/_spikes/opengrid/_recovery-review/m9-takeover/combined-budget-public-restarts-20261128/stage35-five-public-conservation/release.json")
    if (checkout / receipt).exists() or not (checkout / ".git").is_file():
        return checkout
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            cwd=checkout, capture_output=True, text=True, check=False)
    primary = Path(common.stdout.strip()).parent
    return primary if common.returncode == 0 and (primary / receipt).is_file() else checkout


ROOT = d133_archive_root(Path(__file__).resolve().parents[3])
TAKEOVER = ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover"
REPRO = TAKEOVER / "failure-reproductions-20261129"
ORIGINAL = REPRO / "ordinary-adoption/pre-adoption/src/opencad/sim"
REMOTE = "766680eb94a097c2b88e8cc5daddbe21261bfd325ff2ac23ab31ef3e5a4d2053"
SU2 = "c9493be41a5a7d1e99a3eaa2e2077f6560eb8868811eaa380551f9324f9fbb3d"


def verified(path, pin):
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != pin:
            raise ValueError(f"Historical evidence changed at {path}")
    return path


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def stage_monitor():
    source = TAKEOVER / "combined-budget-public-restarts-20261128/stage35-final-failure-reason/verify.py"
    verified(source, "e14d1fa72468bde2614e59d05b72659d7b18986924b9cf258b4b1dc74e7a1998")
    package = importlib.import_module("opencad.sim")
    package.remote = load("opencad.sim.remote", verified(ORIGINAL / "remote.py", REMOTE))
    runpy.run_path(str(source), run_name="__main__")


def equal_pressure_capture(history, capture, proof):
    original = gzip.decompress(capture.read_bytes())
    if hashlib.sha256(original).hexdigest() != proof["portable_44_rows_sha256"]:
        raise ValueError("The archived fine pressure capture changed")
    with history.open("rb") as stream:
        header = stream.readline()
        rows = list(itertools.islice(stream, 8339, 8383))
    if len(rows) != 44 or header + b"".join(rows) != original:
        raise ValueError("The full fine history differs from its earlier 44 complete native rows")


def stage_fine_terminal():
    folder = REPRO / "stage35/followon-terminal"
    campaign = TAKEOVER / "combined-budget-public-restarts-20261128"
    run = campaign / "stage35-followon-coordinator/fine-peak-live-20261129T1702Z"
    accepted_sha = "a0c9e3bfbc5e1e0aeaebe7c577793dbe730dcc5c93a9ea90ae635915e7cdf12e"
    terminal_sha = "11e45742f2f41626a31f37e095e2aee80137c949e7977c7ae4ad3a855f2a5152"
    measured = json.loads(verified(folder / "fine-terminal.json", terminal_sha).read_bytes())
    proof = json.loads(
        verified(
            folder / "fine-pressure-cross-check.json",
            "dceb54225c81dc4ab3e0aa66700e9ef8e37f1b40b3ce69fcc66fcad237006395",
        ).read_bytes()
    )
    source = verified(folder / "read.py", "bc419a732afae2285e28b2b1711e566a42a7215fde023205cd598c2161a3cb45")
    verified(
        campaign / "stage35-five-public-conservation/analyze.py",
        "9bc632d809b9ff93eeb71b0f502695f24d55b65f9450c818a09ee55bd659915b",
    )
    package = importlib.import_module("opencad.sim")
    package.su2 = load("opencad.sim.su2", verified(ORIGINAL / "su2.py", SU2))
    reader = load("d133_accepted_fine_peak", source)
    acceptance = verified(run / "coordinator-accepted-fine.json", accepted_sha)
    received = reader.accepted(acceptance, accepted_sha)
    measured.pop("seconds")
    received.pop("seconds")
    if received != measured or reader.su2 is not package.su2:
        raise ValueError("The accepted fine terminal does not reproduce under its frozen ordinary adapter")
    identity = json.loads(acceptance.read_bytes())
    if not (
        proof["accepted_terminal_sha256"] == received["terminal_sha256"]
        and proof["terminal_audit_sha256"] == terminal_sha
        and proof["retained_full_history_sha256"] == received["history_sha256"]
        and proof["all_44_raw_rows_match_earlier_capture"]
        and proof["pressure_review_matches_earlier_capture"]
    ):
        raise ValueError("The independent pressure proof names a different terminal or window")
    history = run / "execution/native" / identity["issue_id"] / "stage-35/sim/stageRans/level-0.64/peak/history.csv"
    here = Path(__file__).resolve().parent
    equal_pressure_capture(history, here / "public-stage35-pressure-window.csv.gz", proof)
    pressure = load(
        "fine_production_pressure_window",
        verified(
            here / "stage35_pressure_window.py", "7097abc177ed2686d46f5f0bd06cbcb121300748c5c2af877ed7236077a1002d"
        ),
    )
    with history.open(newline="") as stream:
        tail = pressure.check(stream, received["rows"] - 1000, 1000)
    if not (
        len(tail["out_of_band"]) == proof["pressure_breaches"] == received["pressure_final_1000_outside"]
        and tail["out_of_band"][0] == proof["first_breach_in_last_1000"]
        and tail["target_Pa"] == received["pressure_target_pa"]
        and tail["largest_absolute_error_Pa"] == received["pressure_final_1000_worst_pa"]
    ):
        raise ValueError("The independent final pressure window does not reproduce")
    print(
        json.dumps(
            {
                **received,
                "ordinary_adapter_sha256": SU2,
                "original_window_identical_rows": 44,
                "first_breach_in_last_1000": tail["out_of_band"][0],
            },
            allow_nan=False,
        )
    )


def ls89_pointwise():
    folder = REPRO / "ls89"
    path = verified(
        folder / "mur43-pointwise/adapter.py", "f8545b294160bc149d31a2cbce7267674cee7c7d1393bb83a9bfd67016f7d1bf"
    )
    recipe = verified(
        folder / "manufactured/reproduce.py", "0da27348fa7e60645f5d0bcd358caa63b387f0931f8859ceae9460ec3da0e606"
    )
    archived = verified(ORIGINAL / "su2.py", SU2)
    experiment = load("historical_mur43_adapter", path)
    original_loader = experiment.mod

    def load_recipe(name, source):
        module = original_loader(name, source)
        if name == "public_manufactured_replay":
            if source != recipe or module.PINS["su2"] != (ROOT / "src/opencad/sim/su2.py", SU2):
                raise ValueError("Unrecognized MUR43 source recipe")
            module.SU2 = archived
            module.PINS["su2"] = (archived, SU2)
        return module

    experiment.mod = load_recipe
    experiment.main()


if __name__ == "__main__":
    commands = {
        "stage35-monitor": stage_monitor,
        "stage35-fine-terminal": stage_fine_terminal,
        "ls89-pointwise": ls89_pointwise,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=commands)
    commands[parser.parse_args().check]()
