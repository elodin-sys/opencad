"""Quick input, chronology, partial-return and terminal-field controls."""

import csv
import io
import json
import struct
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import collector as c


def csv_bytes(keys, rows):
    stream = io.StringIO()
    w = csv.writer(stream)
    w.writerow(keys)
    w.writerows(rows)
    return stream.getvalue().encode()


def test_native_reference_and_decks():
    spec = c.reference()
    for name, source in spec["source_decks"].items():
        assert c.digest(source.encode()) == spec["input_sha256"]["window/" + name]
    out = c.deck(spec["source_decks"], spec)
    assert out["zone_2.cfg"] == spec["source_decks"]["zone_2.cfg"]
    assert out["zone_1.cfg"].count("Probe{TEMPERATURE}") == 5
    assert "HISTORY_OUTPUT= ( ITER, RMS_RES, CUSTOM )" in out["zone_1.cfg"]
    assert "OUTPUT_WRT_FREQ= 12500" in out["run.cfg"]
    assert "RESTART_SOL= YES" in out["run.cfg"] and "OUTER_ITER= 21" in out["run.cfg"]
    header, rows = c.baseline(spec)
    assert len(header) == 63 and len(rows) == 21
    measured = c.engineering_stations(rows, rows)
    assert set(measured["max_absolute_delta_by_native_column"].values()) == {0}


def test_real_rotating_control_and_rejected_locations(tmp_path):
    packet = HERE / "rotating-control.zip"
    assert c.file_sha(packet) == "5c0f12852b7bc75d70ec1761191a1e7b5f58d7ede76887e2a360ddb166967da3"
    with ZipFile(packet) as z:
        data = json.loads(z.read("receipt.json"))
        sites = {s["label"]: s for s in data["rotor_blade_probes"]}
        blob = z.read("native.log")
        assert c.digest(blob) == data["native_log_sha256"]
        log = tmp_path / "native.log"
        log.write_bytes(blob)
        rows = c.table(z.read("history_0.csv"), 0, c.COUNTERS + c.RESIDUALS + list(sites))
        assert c.selections(log, sites) == (True, {s: True for s in sites})
        for name, site in sites.items():
            temperatures = [float(r[name]) for r in rows]
            assert temperatures == site["four_updates_K"]
            assert abs(temperatures[-1] - site["terminal_restart_K"]) < 5e-8
        log.write_bytes(
            blob
            + f"\nProbe AP1_T is using global point {sites['AP1_T']['gid']}, distance from target location is 0\n".encode()
        )
        assert not c.selections(log, sites)[1]["AP1_T"]
        log.write_bytes(blob.replace(b"distance from target location is 0", b"distance from target location is 0.01"))
        assert not any(c.selections(log, sites)[1].values())


def test_real_failed_native_history_has_four_rows_and_three_probes():
    packet = HERE.parent / "stage35_five_update/fine-peak-candidate-189.zip"
    with ZipFile(packet) as z:
        raw = z.read("captured/diagnostic/history_0.csv")
        columns = c.COUNTERS + c.RESIDUALS + ["AP1_T", "AP2_T", "AP3_T"]
        rows = c.table(raw, 0, columns)
        assert len(rows) == 4
        assert any(float(r["AP1_T"]) < 100 for r in rows)
        with pytest.raises(ValueError, match="columns"):
            c.table(raw, 0, columns + ["GUARD1_T", "GUARD2_T"])
        notes = []
        assert c.table(raw + b"0,4", 0, columns, notes) == rows
        assert notes == ["Incomplete trailing native line"]
        malformed = csv_bytes(columns, [[r[k] for k in columns] for r in [rows[0], rows[0]]])
        with pytest.raises(ValueError, match="sequence"):
            c.table(malformed, 0, columns)


def test_collect_healthy_cold_partial_and_tampered(tmp_path, monkeypatch):
    # Five-point manufactured binary fixture. Its master is the actual archived U202–222
    # station reference with local counters, not an observation on the fine machine.
    spec = c.reference()
    case = tmp_path / "window"
    case.mkdir()
    mesh = tmp_path / "mesh.su2"
    mesh.write_bytes(b"small independent test mesh")
    spec["input_sha256"]["mesh.su2"] = c.file_sha(mesh)
    for n in ["inlet_leak.dat", "inlet_leak_0.dat"]:
        (case / n).write_bytes(b"fixture profile")
        spec["input_sha256"]["window/" + n] = c.file_sha(case / n)
    sites = spec["sites"]
    for i, site in enumerate(sites.values()):
        site["gid"] = i
    for i, z in enumerate(spec["zones"]):
        inp = case / f"initial_{i}.dat"
        inp.write_bytes(f"independent manufactured sector {i}".encode())
        z.update(U201_sha256=c.file_sha(inp), points=5)
    for n, b in c.deck(spec["source_decks"], spec).items():
        (case / n).write_text(b)
    monkeypatch.setattr(c, "reference", lambda: spec)
    head, stock = c.baseline(spec)
    for i, r in enumerate(stock):
        r["Outer_Iter"] = str(i)
    (case / "run.csv").write_bytes(csv_bytes(head, [[r[k] for k in head] for r in stock]))
    for z in (0, 1):
        h = c.COUNTERS + c.RESIDUALS + (list(sites) if z == 0 else [])
        body = []
        for i in range(21):
            temps = [str(101.0 + j) for j in range(5)] if z == 0 else []
            body.append([0, i, 0] + [-4] * 7 + temps)
        (case / f"history_{z}.csv").write_bytes(csv_bytes(h, body))
        fields = c.BASE_FIELDS + (c.GRID_VELOCITY if z == 0 else ())
        vol = struct.pack("<5i", 535532, len(fields), 5, 0, 0) + b"".join(s.encode().ljust(33, b"\0") for s in fields)
        for i, site in enumerate(sites.values()):
            x, y, h = site["xyz"]
            w = 220 * 1803.29513 / 3000
            v = [x, y, h, 1.0, 0.0, 0.0, 0.0, (101 + i) * 287.058 / 0.4 + 0.5, 0.5, 10.0]
            if z == 0:
                v.extend([-w * y, w * x, 0.0])
            vol += struct.pack(f"<{len(v)}d", *v)
        (case / f"restart_{z}.dat").write_bytes(vol)
    log = case / "native.log"
    lines = [
        f"Probe {name} is using global point {site['gid']}, distance from target location is 0"
        for name, site in sites.items()
    ]
    log.write_text("\n".join(lines + ["Exit Success (SU2_CFD)"]) + "\n")
    q = c.read_case(case, log, 0)
    assert q["observation"] == "complete" and q["terminal_whole_zones_at_or_above_100K"]
    assert q["first_observed_probe_below_100K"] is None
    assert all(x["terminal_agrees_at_probe_print_precision"] for x in q["sites"].values())
    rotor = case / "history_0.csv"
    content = rotor.read_bytes().replace(b"101.0", b"99.90", 1)
    rotor.write_bytes(content)
    q = c.read_case(case, log, 0)
    assert q["first_observed_probe_below_100K"] == 202
    assert q["sites"]["AP1_T"]["minimum"]["update"] == 202
    rotor.write_bytes(b"".join(content.splitlines(keepends=True)[:5]) + b"0,4")
    log.write_text("\n".join(lines) + "\n")
    q = c.read_case(case, log, 1)
    assert q["observation"] == "partial" and q["completed_rows"]["history_0.csv"] == 4
    assert len(q["sites"]["GUARD1_T"]["history_K"]) == 4 and not q["terminal_whole_zones"]
    mesh.write_bytes(b"changed mesh")
    with pytest.raises(ValueError, match="Incorrect mesh"):
        c.read_case(case, log, 1)
