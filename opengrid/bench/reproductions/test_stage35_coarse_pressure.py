import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stage35_coarse_pressure as pressure


def write_return(folder):
    with ZipFile(pressure.FIXTURE) as z:
        for name in z.namelist():
            if name.startswith("area/"):
                target = folder / name.removeprefix("area/")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(name))
    return hashlib.sha256((folder / "verified.json").read_bytes()).hexdigest()


def provenance(archive, role):
    def read(name):
        return archive.read(role + "/" + name)

    return pressure.receipt(read, pressure.digest(read("verified.json")))


def test_archived_pair_and_a_new_return_use_the_same_native_pressure_rows(tmp_path):
    saved = pressure.replay(show_readings=True)
    live = pressure.replay(tmp_path, write_return(tmp_path), show_readings=True)
    assert saved == live and live["supplemental_passed"] and not live["fine_late_window_assessed"]
    stock, area = tuple(live["arms"].values())
    assert stock["misses"] == 16 and stock["worst_outer"] == 190
    assert stock["largest_absolute_error_Pa"] == pytest.approx(1630.7573)
    assert area["misses"] == 0 and area["largest_absolute_error_Pa"] == pytest.approx(90.40772)
    assert len(area["PressureOut_2[1]_Pa_outer_0_through_200"]) == 201
    assert max(live["maximum_paired_flow_change_fraction"].values()) == pytest.approx(0.00273328146855)
    path = tmp_path / "capture/run.csv"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="run.csv differs"):
        pressure.replay(tmp_path, pressure.digest((tmp_path / "verified.json").read_bytes()))


def test_same_boot_distinct_occurrences_and_scientific_failures():
    with ZipFile(pressure.FIXTURE) as z:
        stock = provenance(z, "base")
        area = provenance(z, "area")
    # A second independently issued job can reuse the same physical host boot.
    same_host = dict(area[0], boot_id=stock[0]["boot_id"])
    assert pressure.compare(stock, (same_host, area[1]))["supplemental_passed"]
    with pytest.raises(ValueError, match="independent occurrences"):
        pressure.compare(stock, stock)
    failed = pressure.compare(stock, (same_host, stock[1]))
    assert not failed["supplemental_passed"] and failed["arms"]["candidate"]["misses"] == 16
    lines = area[1].decode("ascii").splitlines()
    col = next(i for i, v in enumerate(lines[0].split(",")) if v.strip(' "') == "MassFlowIn_1[1]")
    fields = lines[1].split(",")
    fields[col] = str(1.025 * float(fields[col]))
    lines[1] = ",".join(fields)
    flow_failure = pressure.compare(stock, (same_host, ("\n".join(lines) + "\n").encode("ascii")))
    assert not flow_failure["supplemental_passed"] and flow_failure["arms"]["candidate"]["misses"] == 0

    with pytest.raises(ValueError, match="settings differ"):
        pressure.compare(stock, (dict(area[0], scope=dict(area[0]["scope"], inputs={})), area[1]))


def test_new_return_is_bound_and_incomplete_window_is_unavailable(tmp_path):
    pin = write_return(tmp_path)
    with pytest.raises(ValueError, match="verified.json differs"):
        pressure.replay(tmp_path, "0" * 64)
    file = tmp_path / "issue.json"
    issue = json.loads(file.read_bytes())
    issue["guest"]["inputs"]["/work/case/initial_0.dat"] = "0" * 64
    file.write_text(json.dumps(issue))
    with pytest.raises(ValueError, match="issue.json differs"):
        pressure.replay(tmp_path, pin)
    raw = (tmp_path / "capture/run.csv").read_bytes()
    with pytest.raises(ValueError, match="201 native rows"):
        pressure.measurements(raw[: raw.rindex(b"\n", 0, -1) + 1])
