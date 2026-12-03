from types import SimpleNamespace as NS

import pytest

from opencad.assembly import gates


@pytest.mark.parametrize(
    "case, expected",
    [
        ("complete export", None),
        ("missing measured body", False),
        ("excessive surface distance", False),
        ("missing placement", False),
        ("failed receipt", False),
        ("unreadable receipt", False),
        ("imported STEP", False),
        ("construction input", False),
        ("all supplied", False),
    ],
)
def test_archived_mixed_catalog_assembly(tmp_path, case, expected):
    """A fully verified mixed catalog body can retain the authored result without claiming staging provenance."""
    body = NS(
        name="shaft",
        kind="purchased",
        placed=case != "construction input",
        catalog=NS(kind="step" if case == "imported STEP" else "cylinder", path="shaft.step"),
    )
    parts = [body] if case == "all supplied" else [body, NS(name="hub", kind="modelled", placed=True)]
    contract = NS(
        parts=parts,
        designs=lambda: [] if case == "all supplied" else ["hub"],
        expected_solids=lambda: len(parts),
        acceptance=NS(agreement_volume_rel=0.001, agreement_hausdorff=0.1),
        references=[],
    )
    design = tmp_path / "machine"
    stage = tmp_path / "assemble.json"
    receipt = {"stage": "assemble", "ok": False} if case == "failed receipt" else None
    if case == "unreadable receipt":
        stage.write_text("null")
    ctx = NS(
        load_stage=lambda _: receipt,
        stage_file=lambda _: stage,
        input_step=lambda _: tmp_path / "shaft.step",
        contract=contract,
        name="machine",
        design_dir=design,
        backend_id="build123d",
        contract_path=design / "assembly.yaml",
    )
    identity = {"contract": str(ctx.contract_path), "backend": "build123d"}
    handoff = {
        "stage": "parts",
        "ok": True,
        "missing": [],
        "designs": {"hub": {"gates_ok": True, "handoff": "hub.step"}},
        "provenance": identity,
    }
    measured = {"ok": True, "volume_rel": 0, "hausdorff_mm": 0.2 if case == "excessive surface distance" else 0.001}
    verified = {
        "stage": "verify",
        "ok": True,
        "provenance": identity,
        "program_executes": True,
        "solid_count": {"ok": True, "measured": len(parts), "expected": len(parts)},
        "placements": {
            "ok": True,
            "bodies": [] if case == "missing placement" else [p.name for p in parts if p.placed],
        },
        "agreement": {"bodies": {} if case == "missing measured body" else {"shaft": measured}},
    }
    status, errors = gates._supplied_inputs(ctx, handoff, verified, [body])
    assert status is expected
    assert bool(errors) is (expected is False)
