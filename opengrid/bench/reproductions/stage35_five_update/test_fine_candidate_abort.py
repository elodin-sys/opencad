import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ENTRY = HERE / "mature_limiter.py"
PACKET = HERE / "fine-peak-candidate-189.zip"


def run(*args):
    process = subprocess.run([sys.executable, "-IB", str(ENTRY), *map(str, args)], capture_output=True, text=True)
    return process.returncode, json.loads(process.stdout)


def test_native_failure_and_matched_stock_rows():
    code, actual = run("--fine-candidate-capture")
    assert code == actual["native_exit"] == 1
    assert actual["active_ranks"] == actual["distinct_physical_cores"] == 368
    assert actual["mpi_abort_reporter_rank"] == 356 and actual["all_printed_rows_finite"]
    assert "CSolver::SetResidual_RMS(" in actual["detection_site"] and "NaN" in actual["diagnostic"]
    assert actual["originating_zone"] is actual["originating_equation"] is actual["whole_zone_endpoint"] is None
    assert actual["formal_score"] is None and not actual["same_boot_stock"]
    rows = actual["updates"]
    assert [r["update"] for r in rows] == [1, 2, 3, 4]
    assert rows[-1]["candidate_tip_K"] == pytest.approx({"8898380": 42.26875443, "8898784": 76.15095242, "8899188": 296.2121164})
    assert rows[-1]["stock_tip_K"] == pytest.approx({"8898380": 1.987789812, "8898784": 0.8734298672, "8899188": 43.4094467})
    assert [r["candidate_tip_K"]["8899188"] >= 100 for r in rows] == [False, False, True, True]
    assert rows[0]["candidate_stator_outlet_Pa"] == pytest.approx(99866.35418)
    healthy_code, coarse = run("--mature-peak-temperature", "candidate")
    assert healthy_code == 0 and coarse["temperature_pass"]


def test_missing_or_crossed_capture_is_unavailable(tmp_path):
    changed = tmp_path / "repacked.zip"
    assert run("--fine-candidate-capture", changed)[0] == 2
    with zipfile.ZipFile(PACKET) as src, zipfile.ZipFile(changed, "w") as out:
        for name in src.namelist():
            crossed = name.replace("history_0.csv", "history_1.csv")
            out.writestr(name, src.read(crossed))
    code, result = run("--fine-candidate-capture", changed)
    assert code == 2 and result["status"] == "unavailable" and "updates" not in result
