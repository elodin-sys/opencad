import gzip
import hashlib
import importlib.util
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import startup_window as startup

spec = importlib.util.spec_from_file_location("ls89_port_reader", HERE / "check.py")
ports = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ports)


@pytest.mark.parametrize("window,axial,pitchwise,seconds", [(751, 3196.773, 1348.303, 42.795), (4413, 2784.489, 1251.716, 219.667)])
def test_authentic_stability_and_load_are_independent(window, axial, pitchwise, seconds):
    result, code = startup.replay(window, None, None, ports.pressure_load)
    assert result["row_window"] == "passed" and code == 0
    assert result["time"]["native_wall_s"] == pytest.approx(seconds, abs=.001)
    assert result["time"]["last_observed_row_count"] == window and result["time"]["advancing_ranks"] == 15
    assert result["history"]["unavailable_static_temperature_rows"] == {"In": window, "Out": window}
    assert result["history"]["last_finite_station_values"]["Out"]["derived_static_temperature_K"] > 300
    assert result["terminal_volume"]["points"] == 82782 and result["native_stop_at_iteration_cap"]
    assert result["pressure_load"]["status"] == "failed"
    assert list(c["force_N_m"] for c in result["pressure_load"]["components"].values()) == pytest.approx([axial,pitchwise],abs=.001)
    assert [x["last_printed_native_index"] for x in result["legacy_failures"]] == [700,3950,4400]


def test_original_members_fit_the_source_snapshot():
    assert startup.BUNDLE.stat().st_size < 1 << 20
    with zipfile.ZipFile(startup.BUNDLE) as archive:
        entries = archive.infolist()
        assert len(entries) == len(set(archive.namelist())) == 14
        assert all(e.compress_type == zipfile.ZIP_LZMA and e.date_time == (2026, 12, 1, 0, 0, 0) for e in entries)
        hashes = {e.filename: hashlib.sha256(archive.read(e)).hexdigest() for e in entries}
    canonical = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(canonical).hexdigest() == "3173d1446d3e758bfa41950ee2733e79b7340931917f3f3f1f8be09b356b2a3e"


def packet(tmp_path, modify=None):
    with zipfile.ZipFile(startup.BUNDLE) as z:
        ref=json.loads(z.read("reference.json"))
        files={k:z.read("751/"+k) for k in ref["windows"]["751"]["raw"]}
    if modify:
        modify(files)
    index=tmp_path/"index.json"
    record={"case":"ls-89","condition":"MUR43","updates":751,"solver_sha256":ref["canonical_solver_sha256"],"files":{}}
    for k,data in files.items():
        name=k+".gz" if k in {"history.csv","surface_flow.dat"} else k
        if name.endswith(".gz"):
            data=gzip.compress(data,mtime=0)
        (tmp_path/name).write_bytes(data)
        record["files"][k]={"path":name,"sha256":hashlib.sha256(data).hexdigest()}
    index.write_text(json.dumps(record))
    return index,hashlib.sha256(index.read_bytes()).hexdigest()


def cli(index, pin, *args):
    p=subprocess.run([sys.executable,"-IB",str(HERE/"check.py"),"--startup-window","751","--candidate",str(index),
                      "--candidate-sha256",pin,*args],capture_output=True,text=True)
    return p.returncode,json.loads(p.stdout)


def test_actual_candidate_command_and_sha(tmp_path):
    index,pin=packet(tmp_path)
    code,r=cli(index,pin)
    assert code==0 and r["source"]=="candidate" and r["terminal_volume"]["source"]=="unavailable"
    assert cli(index,pin,"--pressure-load")[0]==1
    assert cli(index,"0"*64)[0]==2
    (tmp_path/"history.csv.gz").write_bytes(b"changed")
    assert cli(index,pin)[0]==2


def test_physical_channel_failure_in_middle_even_if_next_row_recovers(tmp_path):
    def fail(files):
        lines=files["history.csv"].splitlines()
        cols=[v.strip(b' "') for v in lines[0].split(b',')]
        mid=lines[351].split(b',');mid[cols.index(b"PressureOut_1")]=b"-10";lines[351]=b",".join(mid)
        files["history.csv"]=b"\n".join(lines)+b"\n"
    code,r=cli(*packet(tmp_path,fail))
    assert code==1 and "row 350" in r["reason"]


@pytest.mark.parametrize("fault", ["missing_row","wrong_deck","short_clock","rank_alias","bad_surface"])
def test_candidate_cannot_overclaim_evidence(tmp_path,fault):
    def change(f):
        if fault=="missing_row":
            lines=f["history.csv"].splitlines();del lines[35];f["history.csv"]=b"\n".join(lines)
        elif fault=="wrong_deck":
            f["run.cfg"]=f["run.cfg"].replace(b"90405",b"90400")
        elif fault=="bad_surface":
            f["surface_flow.dat"]=f["surface_flow.dat"][:-25]
        else:
            g=json.loads(f["guest.json"])
            if fault=="short_clock":
                g["elapsed_by_history_row"]=g["elapsed_by_history_row"][:10]
            else:
                g["advancing_after_first_history"]["1"]=g["advancing_after_first_history"]["0"]
            f["guest.json"]=json.dumps(g).encode()
    assert cli(*packet(tmp_path,change))[0]==2


def test_report_real_aborted_prefix_without_terminal_surface(tmp_path):
    def aborted(f):
        lines=f["history.csv"].splitlines()
        f["history.csv"]=b"\n".join(lines[:22])+b"\n"
        g=json.loads(f["guest.json"])
        g.update(returncode=1, guard="diagnostic stopped", elapsed_by_history_row=[[1,.5],[21,2.]])
        f["guest.json"]=json.dumps(g).encode()
        del f["surface_flow.dat"]
    code,result=cli(*packet(tmp_path,aborted))
    assert code==1 and result["history"]["rows"]==21 and result["reason"]=="diagnostic stopped"
    assert result["pressure_load"]["status"]=="unavailable"


def test_optional_native_volume_refuses_truncation_and_nonpositive_energy():
    import struct
    import numpy as np
    names=("x","y","Density","Momentum_x","Momentum_y","Energy","Turb_Kin_Energy","Omega")
    head=struct.pack("<5i",535532,8,82782,0,0)+b"".join(n.encode().ljust(33,b"\0") for n in names)
    state=np.zeros((82782,8),dtype="<f8")
    state[:,2]=1;state[:,5]=301000;state[:,6:]=1
    assert startup.volume(head+state.tobytes())["temperature_K"][0] > 400
    state[3,5]=-100
    with pytest.raises(ValueError,match="temperature"):
        startup.volume(head+state.tobytes())
    with pytest.raises(ValueError,match="size"):
        startup.volume(head+state.tobytes()[:-16])


def test_terminal_surface_temperature_is_real_even_if_station_history_slot_is_empty(tmp_path):
    def bad(f):
        lines=f["surface_flow.dat"].splitlines()
        cols=[k.strip(b' "') for k in lines[1].split(b'=',1)[1].split(b',')]
        row=lines[3].split();row[cols.index(b"Temperature")]=b"nan";lines[3]=b" ".join(row)
        f["surface_flow.dat"]=b"\n".join(lines)+b"\n"
    code,out=cli(*packet(tmp_path,bad))
    assert code!=0 and "surface field" in out["reason"]
