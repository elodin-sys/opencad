"""Focused integration checks for the post-write SU2 stage tip fan."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from opencad.sim import su2


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stage_files(tmp_path: Path):
    mesh = tmp_path / "mesh.su2"
    mesh.write_bytes(b"ordinary OpenGrid multizone mesh\n")
    for index in (0, 1):
        (tmp_path / f"manifest_{index}.json").write_text(json.dumps({"zone": index + 1}))
    provenance = {
        "generator": "opengrid",
        "version": "test",
        "topology": "OH",
        "native_to_solver": True,
        "files": {
            "mesh.su2": _sha(mesh),
            **{f"manifest_{index}.json": _sha(tmp_path / f"manifest_{index}.json") for index in (0, 1)},
        },
        "cells": 10,
        "points": 20,
    }
    (tmp_path / "provenance.json").write_text(json.dumps(provenance))
    source_quality = {
        "cells": 6,
        "points": 12,
        "nonpositive": 0,
        "nonpositive_jacobian": 0,
        "distorted": 0,
        "profile": "su2",
        "verdict": "PASS",
        "failed_gates": [],
        "walls": [{"patch": "blade", "max_face_angle_deg": 162.690893}],
    }
    zone = SimpleNamespace(
        hexmesh=object(),
        points=np.zeros((12, 3)),
        patches={"blade1": ({"type": "wall"}, np.array([[0, 1, 2, 3]], dtype=np.int64))},
        cells=6,
        point_count=12,
    )
    other = SimpleNamespace(hexmesh=object(), points=np.zeros((8, 3)), patches={}, cells=4, point_count=8)
    infos = [
        {"quality": source_quality, "mesh_semantic_sha256": "source-semantic"},
        {"quality": {"cells": 4, "points": 8}},
    ]
    markers = {"blade1": [0, 1, 2, 3]}
    return mesh, [zone, other], infos, markers


def test_stage_tip_refinement_is_explicit_rotating_row_input_and_part_of_mesh_identity():
    assert su2.stage_tip_refinement_option({}, "stage") is None
    assert su2.stage_tip_refinement_identity(None) == {}
    with pytest.raises(ValueError, match="only for an SU2 stage"):
        su2.stage_tip_refinement_option({"stage_tip_refinement": '{"row":"rotor"}'}, "rotor")
    with pytest.raises(TypeError, match="JSON mapping"):
        su2.stage_tip_refinement_option({"stage_tip_refinement": True}, "stage")

    option = su2.stage_tip_refinement_option(
        {"stage_tip_refinement": '{"split_fraction":0.125,"row":"rotor"}'}, "stage"
    )
    resolved = su2.resolve_stage_tip_refinement(option, ["rotor", "stator"], ["rotor"])
    assert resolved == {"row": "rotor", "split_fraction": 0.125, "zone": 1}
    assert su2.stage_tip_refinement_identity(resolved) == {
        "stage_tip_refinement": {"row": "rotor", "split_fraction": 0.125}
    }
    assert su2.stage_tip_refinement_identity(resolved) != su2.stage_tip_refinement_identity(
        {"row": "rotor", "split_fraction": 0.0625, "zone": 1}
    )
    with pytest.raises(ValueError, match="not a rotating"):
        su2.resolve_stage_tip_refinement({"row": "stator"}, ["rotor", "stator"], ["rotor"])


def test_mesh_summary_adds_refined_record_and_actual_quality_only_when_present():
    level = SimpleNamespace(label="1", factor=1.0)
    ordinary = su2._mesh_summary(
        {
            "level": level,
            "built": True,
            "meta": {"cells": 100, "mesh_seconds": 2.0, "opengrid_seconds": 1.5},
        }
    )
    assert ordinary == {
        "label": "1",
        "factor": 1.0,
        "cells": 100,
        "built": True,
        "seconds": 2.0,
        "mesher_seconds": 1.5,
    }

    record = {
        "changed": True,
        "minimum_jacobian_bound": 1.25e-15,
        "wall_max_face_angle_deg": {"before": 162.690893, "after": 142.0},
        "record_sha256": "a" * 64,
    }
    quality = {
        "cells": 102,
        "nonpositive": 0,
        "rows": [
            {
                "cells": 62,
                "nonpositive_jacobian": 0,
                "walls": [{"patch": "blade", "max_face_angle_deg": 142.0}],
            }
        ],
    }
    refined = su2._mesh_summary(
        {
            "level": level,
            "built": True,
            "meta": {
                "cells": 102,
                "mesh_seconds": 2.2,
                "opengrid_seconds": 1.5,
                "tip_refinement": record,
                "quality": quality,
            },
        }
    )
    assert refined["tip_refinement"]["changed"]
    assert refined["tip_refinement"]["minimum_jacobian_bound"] == 1.25e-15
    assert refined["tip_refinement"]["wall_max_face_angle_deg"]["after"] == 142.0
    assert refined["tip_refinement"]["record_sha256"] == "a" * 64
    assert refined["quality"] == quality
    assert refined["quality"]["rows"][0]["walls"][0]["max_face_angle_deg"] == 142.0


def test_changed_tip_fan_replaces_mesh_and_propagates_sealed_quality_metadata(tmp_path, monkeypatch):
    import opengrid

    mesh, zones, infos, markers = _stage_files(tmp_path)
    original_sha = _sha(mesh)

    def refine(source, manifest, output, *, zone, split_fraction):
        assert Path(source) == mesh
        assert Path(manifest) == tmp_path / "manifest_0.json"
        assert zone == 1 and split_fraction == 0.125
        Path(output).write_bytes(b"refined OpenGrid multizone mesh\n")
        return SimpleNamespace(
            path=Path(output),
            changed=True,
            reason="subdivided two inward cap rings and the adjoining passage fan",
            original_angles_deg=(170.0, 168.0),
            refined_angles_deg=(140.0, 142.0),
            added_points=4,
            added_cells=2,
            minimum_jacobian_bound=1.25e-15,
            split_fraction=0.125,
        )

    points = np.arange(48, dtype=float).reshape(16, 3)
    cells = np.tile(np.arange(8, dtype=np.int64), (8, 1))
    marker_rows = {"blade1": np.array([[0, 1, 2, 3], [4, 5, 6, 7]], dtype=np.int64)}
    quality = {
        **infos[0]["quality"],
        "cells": 8,
        "points": 16,
        "walls": [{"patch": "blade", "max_face_angle_deg": 142.0}],
        "opengrid": {"profile": "su2", "verdict": "PASS", "hard_gates": [], "hexahedra": {"cells": 8}},
    }
    quality["failed_gates"] = []
    quality["nonpositive_jacobian"] = 0
    refined_hex = SimpleNamespace(semantic_sha256="refined-semantic")
    monkeypatch.setattr(opengrid, "refine_tip_mesh", refine)
    monkeypatch.setattr(
        su2,
        "_refined_stage_zone",
        lambda candidate, zone, source, source_quality: (refined_hex, points, cells, marker_rows, quality),
    )

    record = su2.apply_stage_tip_refinement(
        tmp_path,
        zones,
        infos,
        markers,
        {"row": "rotor", "zone": 1, "split_fraction": 0.125},
    )

    assert record["changed"] and record["source_mesh_sha256"] == original_sha
    assert record["mesh_sha256"] == _sha(mesh) != original_sha
    assert record["before_angles_deg"] == [170.0, 168.0]
    assert record["after_angles_deg"] == [140.0, 142.0]
    assert record["wall_max_face_angle_deg"] == {"before": 162.690893, "after": 142.0}
    assert record["added_points"] == 4 and record["added_cells"] == 2
    assert record["minimum_jacobian_bound"] == 1.25e-15 and record["split_fraction"] == 0.125
    assert infos[0]["quality"] == quality and infos[0]["mesh_semantic_sha256"] == "refined-semantic"
    assert infos[0]["source_mesh_semantic_sha256"] == "source-semantic"
    assert zones[0].cells == 8 and zones[0].point_count == 16
    np.testing.assert_array_equal(np.load(tmp_path / "points_0.npy"), points)
    assert markers["blade1"] == list(range(8))

    stored = json.loads((tmp_path / "tip-refinement.json").read_text())
    assert stored == record
    claimed = stored.pop("record_sha256")
    assert claimed == hashlib.sha256(
        json.dumps(stored, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()
    provenance = json.loads((tmp_path / "provenance.json").read_text())
    assert provenance["cells"] == 12 and provenance["points"] == 24
    assert provenance["files"]["mesh.su2"] == _sha(mesh)
    assert provenance["files"]["tip-refinement.json"] == _sha(tmp_path / "tip-refinement.json")


def test_unsupported_tip_footprint_is_recorded_and_leaves_mesh_untouched(tmp_path, monkeypatch):
    import opengrid

    mesh, zones, infos, markers = _stage_files(tmp_path)
    original = mesh.read_bytes()

    def refuse(source, _manifest, output, *, zone, split_fraction):
        assert zone == 1 and split_fraction is None and not Path(output).exists()
        return SimpleNamespace(
            path=Path(source),
            changed=False,
            reason="footprint has no registered apex followed by two inward rings",
            original_angles_deg=(),
            refined_angles_deg=(),
            added_points=0,
            added_cells=0,
            minimum_jacobian_bound=None,
            split_fraction=None,
        )

    monkeypatch.setattr(opengrid, "refine_tip_mesh", refuse)
    monkeypatch.setattr(
        su2,
        "_refined_stage_zone",
        lambda *_args, **_kwargs: pytest.fail("a refused footprint must not be audited as a changed mesh"),
    )
    record = su2.apply_stage_tip_refinement(
        tmp_path, zones, infos, markers, {"row": "rotor", "zone": 1}
    )

    assert not record["changed"] and "two inward rings" in record["reason"]
    assert mesh.read_bytes() == original and record["mesh_sha256"] == hashlib.sha256(original).hexdigest()
    assert infos[0]["tip_refinement"] == record
    assert not (tmp_path / ".mesh-tip-refined.su2").exists()
    provenance = json.loads((tmp_path / "provenance.json").read_text())
    assert provenance["cells"] == 10 and provenance["points"] == 20
    assert provenance["files"]["mesh.su2"] == hashlib.sha256(original).hexdigest()
    assert provenance["files"]["tip-refinement.json"] == _sha(tmp_path / "tip-refinement.json")
