"""Test the refined observer with genuine stock evidence and an explicitly synthetic matched return."""
import hashlib
import io
import json
import struct
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import refined_window as refined

CONTROL = "0087fb9d36e0e5cf5892c39375e3874a48d4bd5b94d1b8910eb1d8f06b349b1e"


def write(path, obj):
    path.write_text(json.dumps(obj, allow_nan=False))


@pytest.fixture
def synthetic(tmp_path):
    """Change only identities, populations and entering temperatures in copies of real stock observations."""
    cap = tmp_path / "captured"
    cap.mkdir()
    with ZipFile(io.BytesIO(refined.oscillation.signed_file(HERE / "warm21-native.zip", refined.oscillation.PACKET_SHA))) as z:
        for n in refined.oscillation.MEMBERS:
            (cap / n).write_bytes(z.read(n))
    with ZipFile(io.BytesIO(refined.oscillation.signed_file(HERE / "refined-control.zip", CONTROL))) as z:
        for n in z.namelist():
            ((tmp_path if n == "issue.json" else cap) / n).write_bytes(z.read(n))
    spec = refined.asset()
    issue = json.loads((tmp_path / "issue.json").read_bytes())
    for name in ("start", "progress", "native", "end"):
        path = cap / (name + ".json")
        obj = json.loads(path.read_bytes())
        obj.update(registration="a"*64, release_sha256="b"*64, child_token="c"*64)
        write(path, obj)
    issue.update(registered="a"*64, release_sha256="b"*64)
    values = issue["case_files_sha256"]
    values["mesh.su2"] = spec["input_sha256"]["mesh.su2"]
    values["window/initial_0.dat"] = spec["zones"][0]["U201_sha256"]
    observer = tmp_path / "observer"
    package = refined.stage_reader(observer)
    for path in package.rglob("*"):
        if path.is_file():
            values[str(path.relative_to(package))] = refined.collector.file_sha(path)
    write(tmp_path / "issue.json", issue)

    report = json.loads((cap / "observation.json").read_bytes())
    report["verified_entering_inputs"]["mesh.su2"] = values["mesh.su2"]
    report["verified_entering_inputs"]["window/initial_0.dat"] = values["window/initial_0.dat"]
    for key, site in spec["sites"].items():
        entry = report["sites"][key]
        entry.update(refined.collector.summarize_site(entry["history_K"], site["U201_K"]))
    n = spec["zones"][0]["points"]
    report["terminal_whole_zones"][0]["points"] = n
    write(cap / "observation.json", report)
    terminal = json.loads((cap / "terminal-rows.json").read_bytes())
    header = bytearray.fromhex(terminal["0"]["header_hex"])
    struct.pack_into("<i", header, 8, n)
    terminal["0"]["header_hex"] = header.hex()
    write(cap / "terminal-rows.json", terminal)
    return cap, tmp_path / "issue.json"


def compare(fixture):
    cap, issue = fixture
    start = json.loads((cap / "start.json").read_bytes())
    return refined.compare(cap, issue, refined.collector.file_sha(issue), start["boot_id"], start["child_token"])


def test_distinct_healthy_and_unmodified_original(synthetic):
    control = refined.oscillation.run()["baseline"]
    assert control["terminal_whole_zones"][0]["points"] == 9397683
    with pytest.raises(ValueError, match="Different U201"):
        refined.oscillation.run(synthetic[0])
    result = compare(synthetic)
    assert result["status"] == "measured" and result["ranks"] == 368
    assert result["refined"]["sites"]["AP2_T"]["U201_K"] == pytest.approx(721.4901201069289)
    assert result["refined"]["terminal_whole_zones"][0]["points"] == 9398856 and result["terminal_gas_checked"]
    assert all(result["refined_minus_original_K"][n]["mean_absolute_odd_even_gap_K"] == 0 for n in control["sites"])


@pytest.mark.parametrize("change", ("mesh.su2", "window/initial_0.dat", "phase", "gid", "rank", "issued"))
def test_bad_refined_sources(synthetic, change):
    cap, issue = synthetic
    if change in ("mesh.su2", "window/initial_0.dat", "phase"):
        f = cap / "observation.json"
        obj = json.loads(f.read_bytes())
        if change == "phase":
            obj["scheduled_U201_grid_speed_rad_s"] += 1
        else:
            obj["verified_entering_inputs"][change] = "a"*64
        write(f, obj)
    elif change == "gid":
        f = cap / "native.log"
        f.write_bytes(f.read_bytes().replace(b"Probe AP1_T is using global point 8898380", b"Probe AP1_T is using global point 8898784"))
        m = json.loads((cap / "raw-manifest.json").read_bytes())
        m["native.log"].update(returned_sha256=refined.collector.file_sha(f), source_sha256=refined.collector.file_sha(f))
        write(cap / "raw-manifest.json", m)
    elif change == "rank":
        f = cap / "native.json"
        obj = json.loads(f.read_bytes())
        del obj["advancing_rank_to_cpu"]["367"]
        write(f, obj)
    else:
        obj = json.loads(issue.read_bytes())
        obj["case_files_sha256"]["analysis/reader/reference.json"] = "e"*64
        write(issue, obj)
    with pytest.raises(ValueError):
        compare(synthetic)


def test_short_read_and_producer_exit():
    data = b"abc"
    expected = hashlib.sha256(data).hexdigest()
    for script, size in (("import sys;sys.stdout.write('abc');sys.exit(2)", 3),
                         ("import sys;sys.stdout.write('ab')", 3), ("print('abcd')", 3)):
        with pytest.raises(ValueError):
            refined.receive_stream([sys.executable, "-c", script], expected, size)

