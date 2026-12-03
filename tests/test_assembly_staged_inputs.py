"""A placement-only correction must keep the STEP inputs from its accepted assembly stage."""
import json
from types import SimpleNamespace

import pytest

from opencad.assembly import AsmCtx, AssemblyError, assemble
from opencad.io import sha256_file
from opencad.worker.backends import WorkerPending


def test_restage_and_pending_correction_preserve_the_vane(tmp_path):
    ctx = AsmCtx.load("ls-89", backend="build123d")
    ctx.results_dir = tmp_path / "result"
    ctx.part_dir = tmp_path / "parts"
    ctx.results_dir.mkdir()
    receipt = assemble.stage_inputs(ctx)
    assert receipt["ok"]
    ctx.stage_file("assemble").write_text(json.dumps(receipt))
    vane = ctx.input_step("vane")
    stamp = vane.stat()
    assert assemble.stage_inputs(ctx)["inputs"] == receipt["inputs"]

    def wait_for_worker(_):
        raise WorkerPending(SimpleNamespace(id="unit", role="correction", brief_path=tmp_path / "brief.md"))

    with pytest.raises(WorkerPending):
        assemble.run(wait_for_worker, ctx, role="correction")
    assert sha256_file(vane) == receipt["inputs"]["vane"]["sha256"]
    assert (vane.stat().st_ino, vane.stat().st_mtime_ns) == (stamp.st_ino, stamp.st_mtime_ns)

    ctx.contract.part("vane").catalog.translate = [0.25, 0.0, 0.0]
    with pytest.raises(AssemblyError, match="source changed"):
        assemble.run(wait_for_worker, ctx, role="correction")
    assert sha256_file(vane) == receipt["inputs"]["vane"]["sha256"]
    assert assemble.stage_inputs(ctx)["inputs"]["vane"]["sha256"] != receipt["inputs"]["vane"]["sha256"]


def test_only_the_anonymous_root_product_counter_is_ignored(tmp_path):
    old, new = tmp_path / "old.step", tmp_path / "new.step"

    def fixture(serial, label=b"Customer 17", coordinate=b"123."):
        return (b"#7 = PRODUCT('Open CASCADE STEP translator 7.9 " + serial
                + b"',\n  'Open CASCADE STEP translator 7.9 " + serial + b"','',(#8));\n"
                + b"#10 = PRODUCT('" + label + b"','" + label + b"','',(#8));\n"
                + b" " * 150_000 + b"\n#200 = CARTESIAN_POINT('',(" + coordinate + b",0.,0.));\n")

    old.write_bytes(fixture(b"9"))
    new.write_bytes(fixture(b"12345"))
    assert assemble._same_generated_step(old, new)
    for changed in (fixture(b"12345", label=b"Customer 18"), fixture(b"12345", coordinate=b"124."), fixture(b"12345") + b"\n"):
        new.write_bytes(changed)
        assert not assemble._same_generated_step(old, new)

    # A named root's anonymous-looking child label is part of the supplied product hierarchy.
    named_root = b"#3 = PRODUCT('OEM','OEM','',(#8));\n"
    old.write_bytes(named_root + fixture(b"9"))
    new.write_bytes(named_root + fixture(b"12345"))
    assert not assemble._same_generated_step(old, new)

    # Nonstandard or long STEP headers outside the bounded search get exact file comparison.
    old.write_bytes(b" " * 9000 + fixture(b"9"))
    new.write_bytes(old.read_bytes())
    assert assemble._same_generated_step(old, new)
    new.write_bytes(b" " * 9000 + fixture(b"10"))
    assert not assemble._same_generated_step(old, new)
