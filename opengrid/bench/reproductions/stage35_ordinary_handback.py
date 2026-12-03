"""Run the Stage 35 receipt verifier with the OpenCAD modules named in its original edition."""
import importlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from historical_sources import ORIGINAL, ROOT, SU2, TAKEOVER, load, verified


def main():
    campaign = TAKEOVER / "combined-budget-public-restarts-20261128"
    receiver = verified(campaign / "stage35-single-case-handback.py",
                        "7c2bd31e7895e38e2166e470cbb7cdb7858ee841241e2afc4142f6a01f6e7290")
    router = verified(campaign / "stage35-d133-two-cap-handoff/two_cap_route.py",
                      "85354bcf926b38a1c00486c68fbd756802fa3062d12b64f014dc9bf44818a7c8")
    snapshot = ROOT / "results/_spikes/opengrid/m10-fresh-clone/repo"
    assembly = snapshot / "src/opencad/assembly"
    original_sources = {
        ROOT / "src/opencad/sim/su2.py": verified(ORIGINAL / "su2.py", SU2),
        ROOT / "src/opencad/truth/machine.py": verified(
            snapshot / "src/opencad/truth/machine.py", "2041f177cf83bae7e753a0c2bb73d4af22494a569eba3131946e1f83ac254854"),
        ROOT / "src/opencad/assembly/gates.py": verified(
            assembly / "gates.py", "1588c3354f2b82a0fea3a16cced53625c758c1e9e7a55b188950f04e194c1e0c"),
        ROOT / "src/opencad/assembly/simulate.py": verified(
            assembly / "simulate.py", "d70c18ed615682e563310a47832af388d3e42d6dbfe269347ec087667b150f97"),
    }
    for path, archived in original_sources.items():
        name = ".".join(path.relative_to(ROOT / "src").with_suffix("").parts)
        package, _, attribute = name.rpartition(".")
        setattr(importlib.import_module(package), attribute, load(name, archived))

    sys.path.insert(0, str(router.parent))
    bridge = load("two_cap_route", router).b
    sha = bridge.sha
    # The registration names the original worktree paths. Hash their archived bytes.
    design = Path("designs/stage-35/assembly.yaml")
    original_files = {**original_sources, ROOT / design: verified(
        snapshot / design, "2a6ddb62ca947ac2d37ec6da703b8b7320082e4532e00d70c253a507ac4f94f0")}
    bridge.sha = lambda path: sha(original_files.get(path, path))
    return load("stage35_original_handback", receiver).main()


if __name__ == "__main__":
    print(json.dumps(main(), allow_nan=False))
