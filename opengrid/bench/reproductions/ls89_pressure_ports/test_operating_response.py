import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ls89_operating_response", HERE / "operating_response.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_six_original_fields_and_primary_control(capsys):
    assert module.main([]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["snapshots"] == 6
    assert report["minimum_absolute_underload_N_per_m"] == pytest.approx([101.3437788875, 17.1397916925])
    assert report["minimum_suction_change_shortfall"] == pytest.approx(0.00718, abs=0.00001)
    assert report["force_change_overlaps_experiment"] == [True, True]
    assert report["healthy_pressure_taps_overlap_each_sample"] == [True] * 7


def test_surface_order_and_corrupt_connectivity(tmp_path):
    def write(name, points, indices):
        p = tmp_path / name
        p.write_text('VARIABLES = "x","y","Pressure"\n'
                     'ZONE NODES= 3, ELEMENTS= 3, DATAPACKING=POINT, ZONETYPE=FELINESEG\n'
                     + "\n".join([*points, *indices]) + "\n")
        return p
    a, b, c = "0 0 42", "0 1 43", "1 0 44"
    original = write("one.dat", [a, b, c], ["1 2", "2 3", "3 1"])
    reordered = write("two.dat", [b, c, a], ["2 1", "3 2", "1 3"])
    assert module.read_surface(original) == module.read_surface(reordered)
    assert module.main(["--surface", str(original)]) == 2
    with pytest.raises(ValueError, match="indices"):
        module.read_surface(write("bad.dat", [a,b,c], ["1 9","2 3","3 1"]))
