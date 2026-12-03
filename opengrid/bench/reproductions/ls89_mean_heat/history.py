"""Prepare bounded stock SU2 surface recording or reduce its original MUR235 snapshots."""
import argparse
import csv
import gzip
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from ls89_mean_heat import check as heat


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def one_snapshot(path, mesh):
    points, rows, meta = mesh
    surface, edges = heat.su2.read_tecplot_surface(path)
    heat.need(all(k in surface and np.isfinite(surface[k]).all() for k in ("x", "y", "Pressure", "Heat_Flux"))
              and (surface["Pressure"] > 0).all(), "Incomplete native heat/pressure data")
    if "Density" in surface:
        heat.need(np.isfinite(surface["Density"]).all() and (surface["Density"] > 0).all(), "Invalid recorded native density")
    heat.returned_wall(points, rows, surface, edges)
    profile = heat.su2.blade_series(surface, meta, points, rows, 182800., 413.3, 301.15, {"gamma": 1.4})
    return heat.mean(profile["heat_transfer_coefficient"])


def geometry(level):
    points = np.load(level / "points.npy", allow_pickle=False)
    meta = heat.read(level / "mesh.json")
    rows = {k: np.array(v) for k, v in heat.read(level / "blade_rows.json").items()}
    mesh = level / "mesh.su2"
    cells = heat.mesh_wall(mesh, points, rows)
    m = heat.read(level / "manifest.json"); p = heat.read(level / "provenance.json")
    heat.need(m["case_semantic_sha256"] == heat.SECTION and m["profile"] == "su2" and m["subject"] == "section"
              and meta["passage"] == "cascade" and meta["pitch_mm"] == 57.5 and meta["cells"] == cells
              and p["files"]["mesh.su2"] == sha(mesh) and p["files"]["manifest.json"] == sha(level / "manifest.json")
              and meta["mesh_semantic_sha256"] == m["mesh_semantic_sha256"]
              and meta["manifest_semantic_sha256"] == m["semantic_sha256"] == p["manifest_semantic_sha256"]
              and meta["blade_rows"] == {k:v.tolist() for k,v in rows.items()}, "Mismatched MUR235 mesh or blade rows")
    if meta.get("blade_coordinate") is not None:
        heat.su2._check_blade_checkpoint(meta, level, p["files"]["mesh.su2"])
    return points, rows, meta


def capture_deck(text, stride):
    cfg = heat.physical(text)
    heat.need(cfg["KIND_TURB_MODEL"] == "SST" and cfg.get("TIME_DOMAIN","NO") == "NO"
              and cfg.get("MULTIZONE_PROBLEM","NO") == "NO" and cfg.get("HISTORY_WRT_FREQ_INNER","1") == "1",
              "Require ordinary single-zone steady SST with every history row")
    heat.need(cfg["MESH_FILENAME"] == "../mesh.su2" and cfg["SURFACE_FILENAME"] == "surface_flow"
              and cfg["CONV_FILENAME"] == "history" and cfg["TABULAR_FORMAT"] == "CSV", "Unsupported native output paths")
    formats = [v.strip() for v in cfg["OUTPUT_FILES"].strip("() ").split(",")]
    freq = [int(v.strip()) for v in cfg["OUTPUT_WRT_FREQ"].strip("() ").split(",")]
    heat.need(formats == ["RESTART", "SURFACE_TECPLOT_ASCII"] and len(freq) in (1,2) and min(freq)>0,
              "Expected original restart and Tecplot surface output")
    fields = set(x.strip() for x in cfg["VOLUME_OUTPUT"].strip("() ").split(","))
    heat.need({"COORDINATES","PRIMITIVE"} <= fields and cfg.get("MATH_PROBLEM","DIRECT") == "DIRECT"
              and cfg.get("FIXED_CL_MODE","NO") == "NO", "Unsupported field set or solver mode")
    heat.need(type(stride) is int and 1 <= stride <= int(cfg["ITER"]), "Invalid sampling stride")
    def replace(key, value):
        nonlocal text
        if key in cfg:
            text, n = re.subn(r"(?m)^([ \t]*"+key+r"[ \t]*=)[^%\n]*", lambda m:m[1]+" "+value+" ", text)
            heat.need(n == 1, f"No unique {key} entry")
        else:
            text = text.rstrip("\n")+"\n"+key+"= "+value+"\n"
    replace("OUTPUT_WRT_FREQ", f"{freq[0]}, {stride}")
    replace("WRT_SURFACE_OVERWRITE", "NO")
    return text, cfg


def plan(level, stride):
    source = level / "MUR235"
    deck, cfg = capture_deck((source/"run.cfg").read_text(), stride)
    geometry(level)
    hold = ["mesh.su2", "points.npy", "mesh.json", "blade_rows.json", "manifest.json", "provenance.json"]
    if heat.read(level/"mesh.json").get("blade_coordinate") is not None:
        hold.append("markers.json")
    seeded = cfg.get("RESTART_SOL","NO") == "YES"
    heat.need(not seeded or cfg["SOLUTION_FILENAME"] == "initial.dat", "Unrecognized warm state")
    record = {"schema":"opencad.mur235-heat-recording/1", "stride":stride, "max_iterations":int(cfg["ITER"]),
              "original_deck_sha256":sha(source/"run.cfg"),"capture_deck_sha256":hashlib.sha256(deck.encode()).hexdigest(),
              "mesh_files":{name:sha(level/name) for name in hold},
              "initial_sha256":sha(source/"initial.dat") if seeded else None}
    return deck, record


def open_history(path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", newline="")
    return path.open(newline="")


def history_end(path, maximum):
    last = -1
    with open_history(path) as stream:
        rows = csv.reader(stream, skipinitialspace=True)
        header = [v.strip() for v in next(rows, [])]
        heat.need(len(set(header)) == len(header) and {"Inner_Iter","Time_Iter","Outer_Iter"} <= set(header),
                  "Invalid native history header")
        t,o,i = (header.index(k) for k in ("Time_Iter","Outer_Iter","Inner_Iter"))
        for row in rows:
            heat.need(len(row)==len(header) and int(row[t])==int(row[o])==0 and int(row[i])==last+1,
                      "Incomplete or restarted native history")
            last += 1
    heat.need(0<=last<maximum, "No admissible native history")
    return last


def collect(level, run, saved, pin):
    saved_plan = heat.read(heat.checked(saved, pin))
    _, expected = plan(level,saved_plan["stride"])
    heat.need(saved_plan==expected and sha(run/"run.cfg")==expected["capture_deck_sha256"], "Different capture plan or run deck")
    heat.need(sha(run.parent/"mesh.su2")==expected["mesh_files"]["mesh.su2"], "Native run references a different neighboring mesh")
    if expected["initial_sha256"] is not None:
        heat.need(sha(run/"initial.dat")==expected["initial_sha256"], "Recording used a different entering field")
    hist = run/"history.csv"; end = history_end(hist,expected["max_iterations"])
    ids = sorted(set(range(expected["stride"], end+1, expected["stride"])) | {end})
    named = {f"surface_flow_{i:06d}.dat":i for i in ids}
    heat.need({f.name for f in run.glob("surface_flow_*.dat")} == named.keys(),
              "Missing, unplanned or stale numbered surface")
    mesh = geometry(level)
    readings = []
    for name, i in named.items():
        path=run/name
        readings.append({"inner_index":i,"completed_updates":i+1,"surface_sha256":sha(path),
                         "surface_bytes":path.stat().st_size,"mean_W_m2_K":one_snapshot(path,mesh)})
    heat.need(sha(run/"surface_flow.dat")==readings[-1]["surface_sha256"], "Final surface and numbered copy differ")
    return {"plan_sha256":pin,"native_deck_sha256":expected["capture_deck_sha256"],"mesh_sha256":expected["mesh_files"]["mesh.su2"],
            "history_sha256":sha(hist),"terminal_alias_sha256":readings[-1]["surface_sha256"],"samples":readings,
            "recorded_against_available_history":True,"convergence_assessed":False,"official_score_assessed":False}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    prep=sub.add_parser("prepare")
    prep.add_argument("--level",type=Path,required=True);prep.add_argument("--stride",type=int,required=True)
    prep.add_argument("--output-directory",type=Path,required=True)
    take=sub.add_parser("collect")
    for opt in ("level","run","plan","out"):take.add_argument("--"+opt,type=Path,required=True)
    take.add_argument("--plan-sha256",required=True)
    a=p.parse_args(argv)
    try:
        if a.command=="prepare":
            deck, record=plan(a.level,a.stride)
            raw=json.dumps(record,indent=2,allow_nan=False)+"\n"
            a.output_directory.mkdir(exist_ok=False)
            (a.output_directory/"run.cfg").write_text(deck)
            where=a.output_directory/"plan.json";where.write_text(raw)
            print(json.dumps({"plan":str(where),"sha256":sha(where)}))
        else:
            body=json.dumps(collect(a.level,a.run,a.plan,a.plan_sha256),indent=2,allow_nan=False)+"\n"
            with a.out.open("x") as f:f.write(body)
        return 0
    except (ValueError,OSError,EOFError,KeyError,IndexError,TypeError,csv.Error) as e:
        print(json.dumps({"unavailable":str(e)}),file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
