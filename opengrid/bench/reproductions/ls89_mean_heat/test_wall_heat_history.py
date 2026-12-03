import json
import math
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import history as h
from ls89_mean_heat.test_mean_heat import fixture


def test_curved_signed_surface_is_not_the_arclength_instrument(tmp_path):
    fixture(tmp_path)
    base=tmp_path/"sim/cascadeRans/level-1"
    mesh=h.geometry(base)
    p=base/"MUR235/surface_flow.dat"
    fields,edges=h.heat.su2.read_tecplot_surface(p)
    lines=p.read_text().splitlines()
    start=next(i for i,l in enumerate(lines) if l.startswith("ZONE NODES="))+1
    n=len(fields["x"])
    q=np.array([100.,-100.,100.,-100.])
    assert n==len(q)
    for i in range(n):
        fields_at_i=lines[start+i].split();fields_at_i[-1]=str(q[i]);lines[start+i]=" ".join(fields_at_i)
    p.write_text("\n".join(lines)+"\n")
    got=h.one_snapshot(p,mesh)
    xy=np.column_stack([fields['x'],fields['y']])
    N=np.zeros_like(xy);L=np.zeros(n)
    for a,b in edges:
        v=xy[b]-xy[a];w=np.array([-v[1],v[0]])/2
        N[a]+=w;N[b]+=w;L[a]+=np.linalg.norm(v)/2;L[b]+=np.linalg.norm(v)/2
    areas=np.linalg.norm(N,axis=1)
    assert got==pytest.approx(100/112.15)
    assert (q@areas)/(L.sum()*112.15)==pytest.approx(0.,abs=1e-14)
    assert np.dot(abs(q),areas)/(sum(L)*112.15) < .9*got


def test_one_occurrence_sample_cadence_missing_and_truncation(tmp_path):
    fixture(tmp_path)
    lev=tmp_path/"sim/cascadeRans/level-1";src=lev/"MUR235";run=lev/"new";run.mkdir()
    deck=src/"run.cfg"
    with deck.open("a") as f:
        f.write("\nITER=10\nMESH_FILENAME=../mesh.su2\nSURFACE_FILENAME=surface_flow\nCONV_FILENAME=history\nTABULAR_FORMAT=CSV\nOUTPUT_FILES=(RESTART,SURFACE_TECPLOT_ASCII)\nVOLUME_OUTPUT=(COORDINATES,SOLUTION,PRIMITIVE)\nOUTPUT_WRT_FREQ=10\n")
    planned=tmp_path/"plan"
    assert h.main(["prepare","--level",str(lev),"--stride","4","--output-directory",str(planned)])==0
    shutil.copy(planned/"run.cfg",run/"run.cfg")
    assert "OUTPUT_WRT_FREQ= 10, 4" in (run/"run.cfg").read_text()
    for n in ("surface_flow_000004.dat","surface_flow_000008.dat","surface_flow_000009.dat","surface_flow.dat"):
        shutil.copy(src/"surface_flow.dat",run/n)
    history=run/"history.csv"
    history.write_text('Time_Iter,Outer_Iter,Inner_Iter\n'+''.join(f'0,0,{i}\n' for i in range(10)))
    args=(lev,run,planned/"plan.json",h.sha(planned/"plan.json"))
    ret=h.collect(*args)
    assert [r["completed_updates"] for r in ret["samples"]]==[5,9,10]
    assert all(math.isclose(r["mean_W_m2_K"],600.) for r in ret["samples"])
    missing=run/"surface_flow_000008.dat";missing.unlink()
    with pytest.raises(ValueError,match="numbered"):h.collect(*args)
    shutil.copy(src/"surface_flow.dat",missing)
    with history.open("a") as f:f.write("0,0\n")
    with pytest.raises(ValueError,match="history"):h.collect(*args)


def test_prepared_skin_and_solver_settings_are_bound(tmp_path):
    original="SOLVER=EULER\n"
    with pytest.raises((ValueError,KeyError)):h.capture_deck(original,10)
    f=tmp_path/"history.csv"
    f.write_text('Inner_Iter,Time_Iter,Outer_Iter\n0,0,0\n2,0,0\n')
    with pytest.raises(ValueError,match="history"):h.history_end(f,10)
