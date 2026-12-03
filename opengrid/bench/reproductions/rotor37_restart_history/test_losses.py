import gzip
import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("single_row_losses", HERE / "losses.py")
losses = importlib.util.module_from_spec(spec)
spec.loader.exec_module(losses)


def test_the_original_and_repaired_two_rank_outputs():
    data = json.loads(gzip.decompress((HERE / "single-row-losses.json.gz").read_bytes()))
    original = losses.check_losses(data["deck"], data["original"])
    assert original["mismatched_rows"] == {"KELC": 1, "TPLC": 1}
    assert losses.check_losses(data["deck"], data["repaired"])["matched"]
    for wrong in ("TURBO_PERF_KIND= TURBINE", "TURBO_PERF_KIND= (COMPRESSOR, COMPRESSOR)"):
        with pytest.raises(ValueError, match="single axial"):
            losses.check_losses(data["deck"].replace("TURBO_PERF_KIND= COMPRESSOR", wrong), data["repaired"])
    with pytest.raises(ValueError, match="one blade row"):
        losses.check_losses(data["deck"], data["repaired"].replace("KELC_1", "KELC_2"))
    text = ("Time_Iter,Outer_Iter,Inner_Iter,KELC_1,KELC_all,TPLC_1,TPLC_all\n"
            "0,0,0,1.00000000000000000,1.00000000000000001,1,1.0\n")
    assert losses.check_losses(data["deck"], text)["mismatched_rows"] == {"KELC": 1, "TPLC": 0}
