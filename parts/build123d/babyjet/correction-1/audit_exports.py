"""Read-only audit of the fresh critic export and the failed domain reconstruction."""

import hashlib
import json
from pathlib import Path

from OCP.BRepCheck import BRepCheck_Analyzer

from opencad.geomcheck import brep

work = Path(__file__).resolve().parent
assembly_dir = work.parent
repo = assembly_dir.parents[2]
results = repo / "results/build123d/babyjet"

source_air = brep.read_step(work / "_check-export/bodies/air.step")
raw_air = brep.read_step(results / "export/bodies/external_air-derived.step")
assembly = brep.read_step(work / "_check-export/babyjet.step")


def describe(shape):
    return {
        "volume_mm3": brep.volume_props(shape)["volume"],
        "bbox": brep.bbox(shape),
        "solid_count": len(brep.solids(shape)),
        "valid": bool(BRepCheck_Analyzer(shape).IsValid()),
    }


probes = {
    "seed": (35, 0, -50),
    "outlet": (35, 0, 119),
    "inlet_tap_positive": (55, 0, -30),
    "inlet_tap_negative": (-55, 0, -30),
    "stator_tap_positive": (55, 0, 100),
    "stator_tap_negative": (-55, 0, 100),
    "padding_positive_x": (66, 0, -30),
    "padding_negative_x": (-66, 0, -30),
    "padding_positive_y": (0, 66, -30),
    "padding_negative_y": (0, -66, -30),
    "web_leakage": (4.5, 0, 37),
    "sleeve_leakage": (18.25, 0, 45),
}
path_points = [(x, 0, -30) for x in (35, 52, 53.5, 54.5, 55.5, 56.5, 58, 64, 66)]
source = describe(source_air)
diagnosis = {
    "exported_air": source,
    "raw_derived_air": describe(raw_air),
    "probes": {
        name: {
            "point": point,
            "exported_air": brep.classify_points(source_air, [point])[0],
            "raw_derived_air": brep.classify_points(raw_air, [point])[0],
        }
        for name, point in probes.items()
    },
    "raw_inlet_tap_path": {
        "points": path_points,
        "states": brep.classify_points(raw_air, path_points),
    },
    "source_cap_branch": {
        "inlet_excess_mm": -60 - source["bbox"][0][2],
        "outlet_excess_mm": source["bbox"][1][2] - 120,
        "threshold_mm": 2,
        "uses_source_opening_radius": False,
    },
}
(work / "leak-diagnosis.json").write_text(json.dumps(diagnosis, indent=2) + "\n")

log_lines = (work / "assembly-check.log").read_text().splitlines()
leaf_gates = {}
for leaf in ("stator-duct", "rotor", "inlet-duct"):
    folder = results / "parts" / leaf
    gates = json.loads((folder / "gate_feedback.json").read_text())
    edits = json.loads((folder / "edit.json").read_text())
    leaf_gates[leaf] = {
        "failed_gates": gates["failed"],
        "edit_stage_ok": edits["ok"],
        "declared_edits": edits["declared"],
        "restore_ok": edits["restore"]["ok"],
    }

identity = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
placements = json.loads((work / "_check-export/placements.json").read_text())
summary = {
    "requested_gate_correction_complete": False,
    "source_critic_pass": "assembly check-source PASS (babyjet, build123d)" in log_lines,
    "critic_ok_lines": sum(line.startswith("ok ") for line in log_lines),
    "critic_fail_lines": sum(line.startswith("FAIL") for line in log_lines),
    "solid_count": len(brep.solids(assembly)),
    "valid_solids": sum(BRepCheck_Analyzer(s).IsValid() for s in brep.solids(assembly)),
    "mechanical_agreements_passed": sum(line.startswith("ok   agreement ") for line in log_lines),
    "joint_checks_passed": sum(line.startswith("ok   joint ") for line in log_lines),
    "clearance_checks_passed": sum(line.startswith("ok   clearance ") for line in log_lines),
    "source_sha256": hashlib.sha256((assembly_dir / "main.py").read_bytes()).hexdigest(),
    "checkpoint_matches_main": (assembly_dir / "checkpoint.py").read_bytes() == (assembly_dir / "main.py").read_bytes(),
    "placement_count": len(placements),
    "all_placements_identity": all(matrix == identity for matrix in placements.values()),
    "exported_air": source,
    "contract_volume_expected_mm3": 1191339.0581310533,
    "contract_volume_band_mm3": 397113.0193770178,
    "leaf_gates": leaf_gates,
    "assembly_views_opened": True,
    "diagnosis": "Required fluid-only closures are absent from the domain evaluator reconstruction; part gates are independent of assembly source.",
}
(work / "verification-summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps(summary, indent=2))
