"""Recompute the five completed D133 cases on the same recorded solver and release identities."""

import argparse
import hashlib
import importlib.util
import json
import math
import runpy
import sys
from pathlib import Path

import numpy as np

ROOT = runpy.run_path(str(Path(__file__).with_name("historical_sources.py")))["ROOT"]
TAKEOVER = ROOT / "results/_spikes/opengrid/_recovery-review/m9-takeover"
FIVE = TAKEOVER / "combined-budget-public-restarts-20261128/stage35-five-public-conservation"
PRESERVED = TAKEOVER / "failure-reproductions-20261129/ordinary-adoption/pre-adoption"
RELEASE = "a86113e2e75c906be0a54d52cb047eb42700c1c62099d06c2b195c80bb30e6d1"
ORIGINAL_SU2 = "c9493be41a5a7d1e99a3eaa2e2077f6560eb8868811eaa380551f9324f9fbb3d"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checked(path, pin):
    if not path.is_file() or sha(path) != pin:
        raise ValueError(f"Missing or changed historical input {path}")
    return path


def adapter():
    name = Path("src/opencad/sim/su2.py")
    source = ROOT / name
    if sha(source) != ORIGINAL_SU2:
        source = checked(PRESERVED / name, ORIGINAL_SU2)
    spec = importlib.util.spec_from_file_location("opencad.sim._d133_history_adapter", source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def replay(purpose, edition):
    release = json.loads(checked(FIVE / "release.json", RELEASE).read_bytes())
    method = release["ordinary_edition"]
    if edition is not None and edition != method:
        raise ValueError("Unregistered or different edition. Its evidence must be assessed independently.")
    files = release["files"]
    for name in ("analyze.py", "preflight.py", "readback.json"):
        checked(FIVE / name, files[name])
    original = runpy.run_path(str(FIVE / "preflight.py"))
    measurement = json.loads((FIVE / "readback.json").read_bytes())
    checked(original["FIVE"], original["FIVE_PIN"])
    solver = adapter()
    for slot, row in measurement["cases"].items():
        checked(ROOT / row["terminal_source"], row["source_sha256"])
        history = solver.read_history(checked(ROOT / row["native_history"], row["native_history_sha256"]))
        stations = solver.stage_history(history)
        n = len(stations["MassFlowIn_1"])
        if n != row["rows"] or round(n * solver.TAIL) != row["interface_tail_rows"]:
            raise ValueError(f"Historical averaging window changed for {slot}")
        (interface,) = solver.stage_interface_balance(history, [36, 46])
        inlet = abs(float(np.mean(stations["MassFlowIn_1"][-50:]))) * 36
        outlet = abs(float(np.mean(stations["MassFlowOut_1"][-50:]))) * 46
        flux = row["full_annulus_mdot_last50_kg_s"]
        if not (inlet == flux["stage_in"] and outlet == flux["stage_out"] and flux["leak"] == 0.0505):
            raise ValueError(f"Changed end-to-end mass measurement for {slot}")
        values = {"mass_balance": abs(inlet + flux["leak"] - outlet) / inlet}
        for quantity in ("mass", "total_enthalpy", "axial_momentum", "tangential_momentum"):
            values["interface_" + quantity] = interface[quantity]
        previous = row["relative_defects"]
        if previous.keys() != values.keys() or not all(
            math.isclose(v, previous[k], abs_tol=1e-12, rel_tol=0) for k, v in values.items()
        ):
            raise ValueError(f"Different native defect for {slot}")
    return original["decide"](method, purpose, measurement)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--purpose", choices=["all-pass-assembly", "diagnostic"], required=True)
    cli.add_argument("--edition")
    args = cli.parse_args()
    try:
        code, result = replay(args.purpose, args.edition)
    except (KeyError, OSError, ValueError, TypeError, ImportError) as exc:
        code = 3
        result = {
            "status": "unassessed_evidence_refused",
            "reason": str(exc),
            "paid_or_solver_authorization": False,
            "scientific_score_produced": False,
        }
    print(json.dumps(result, indent=2, allow_nan=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
