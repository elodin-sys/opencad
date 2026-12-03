#!/usr/bin/env python3
"""Write the Rotor 37 truth bodies as one STEP (rotor, hub_front, hub_rear, casing, in place, unchanged).

Usage: python scripts/assemble_rotor37_truth.py <case-dir>

The derived bodies (scripts/derive_rotor37_truth.py) are already in the assembly frame; this only collects them into one
compound so the scorer and its mutants can read the placed machine from one file. Every body's volume is re-measured from
the written file.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopoDS import TopoDS_Compound

from opencad.geomcheck import brep
from opencad.truth.mutants import write_step

BODIES = ("rotor", "hub_front", "hub_rear", "casing")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("case_dir", type=Path)
    case = ap.parse_args().case_dir
    comp = TopoDS_Compound()
    bld = BRep_Builder()
    bld.MakeCompound(comp)
    volumes = {}
    for b in BODIES:
        shape = brep.read_step(case / "truth" / f"{b}.step")
        volumes[b] = brep.volume_props(shape)["volume"]
        for s in brep._explore(shape, TopAbs_SOLID):
            bld.Add(comp, s)
    out = case / "truth" / "rotor37-assembly.step"
    write_step(comp, out)
    solids = brep._explore(brep.read_step(out), TopAbs_SOLID)
    written = sorted(brep.volume_props(s)["volume"] for s in solids)
    expected = sorted(volumes.values())
    worst = max(abs(a - b) / b for a, b in zip(written, expected)) if len(written) == len(expected) else float("inf")
    print(f"{out}: {len(solids)} solids; volumes {', '.join(f'{b} {v:.1f}' for b, v in volumes.items())} mm3; "
          f"largest relative change {worst:.2e}")
    return 0 if len(solids) == len(BODIES) and worst < 1e-6 else 1


if __name__ == "__main__":
    sys.exit(main())
