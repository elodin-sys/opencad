import gzip
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ls89_mean_heat import trajectory_energy as energy
from ls89_mean_heat.test_mean_heat import DECK


def test_port_heat_separates_energy_carried_by_net_mass():
    result = energy.passage_heat(3, 2, 25, 20)
    assert result["advected_in_minus_out_W_m"] == 35
    assert result["at_equal_inlet_flow_W_m"] == 15
    assert result["net_mass_times_outlet_enthalpy_W_m"] == 20
    assert energy.passage_heat(3, 2, 20, 20)["at_equal_inlet_flow_W_m"] == 0
    with pytest.raises(ValueError):
        energy.passage_heat(0, 2, 25, 20)


def test_signed_blade_heat_uses_native_vertex_area():
    points = np.array([[0., 0.], [1., 0.], [1., 1.], [0., 1.]])
    rows = {"top": [0, 3, 2], "bottom": [0, 1, 2]}
    q = np.array([2., -1., 2., -1.])
    assert energy.wall_heat(points, rows, q) == pytest.approx(2**.5)
    assert energy.wall_heat(points, rows, -q) == pytest.approx(-(2**.5))


def test_startup_trace_preserves_signed_reversal_and_recovers_forward_flow(tmp_path):
    deck = tmp_path / "run.cfg"
    deck.write_text(DECK + "ITER=4\nMARKER_MONITORING=( blade )\n")
    path = tmp_path / "history.csv.gz"
    header = ",".join(("Time_Iter", "Outer_Iter", "Inner_Iter", *energy.STATIONS, "HF"))
    with gzip.open(path, "wt") as f:
        f.write(header + "\n0,0,0,3,2,25,20,1\n0,0,1,3,-1,25,20,2\n"
                "0,0,2,0,1,25,20,3\n0,0,3,3,2,25,20,4\n")
    rows = energy.heat_history(deck, path)["samples"]
    assert [r["both_stations_flow_forward"] for r in rows] == [True, False, False, True]
    assert [r["at_equal_inlet_flow_W_m"] for r in rows] == [15, None, None, 15]
    assert [r["advected_in_minus_out_W_m"] for r in rows] == [35, 95, -20, 35]
    assert rows[1]["outlet_flow_kg_s_m"] == -1
    with pytest.raises(ValueError, match="positive passage throughflow"):
        energy.passage_heat(3, -1, 25, 20)


def test_integrated_history_keeps_signed_heat_and_requires_single_blade(tmp_path):
    deck = tmp_path / "run.cfg"
    deck.write_text(DECK + "ITER=2\nMARKER_MONITORING=( blade )\n")
    history = tmp_path / "history.csv"
    header = ",".join(("Time_Iter", "Outer_Iter", "Inner_Iter", *energy.STATIONS, "HF"))
    history.write_text(header + "\n0,0,0,3,2,25,20,-7\n0,0,1,4,4,20,19,1\n")
    records = energy.heat_history(deck, history)["samples"]
    assert [r["signed_blade_heat_W_m"] for r in records] == [-7, 1]
    assert [r["at_equal_inlet_flow_W_m"] for r in records] == [15, 4]
    history.write_text(history.read_text().replace("HF", "unrelated"))
    with pytest.raises(ValueError, match="TOTAL_HEATFLUX"):
        energy.heat_history(deck, history)
    deck.write_text(DECK + "ITER=2\nMARKER_MONITORING=( blade, inlet )\n")
    with pytest.raises(ValueError, match="only the blade"):
        energy.heat_history(deck, history)
