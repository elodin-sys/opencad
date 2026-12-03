import csv
import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

DIR = Path(__file__).resolve().parent
reader = runpy.run_path(str(DIR / "public_cases.py"))


def cli(folder, *args):
    return subprocess.run(
        [sys.executable, "-IB", str(folder / "public_cases.py"), *args],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
    )


def test_public_data_only(tmp_path):
    for name in (
        "public_cases.py",
        "stage35_pressure_window.py",
        "public-flow-samples.json.gz",
        "public-stage35-pressure-window.csv.gz",
    ):
        shutil.copyfile(DIR / name, tmp_path / name)
    result = cli(tmp_path)
    assert result.returncode == 1, result.stderr
    output = json.loads(result.stdout)
    cases = output["cases"]
    assert not output["official_score_assessed"] and not output["selected_screens_passed"]
    assert cases["stage-35"]["outside_band"] == 7 and cases["stage-35"]["first_bad_row"] == 8363
    assert cases["rotor-37"]["trend"] == "divergent"
    assert all(level["measurements_outside"] == 10 for level in cases["ls-89"]["levels"].values())
    (tmp_path / "public-flow-samples.json.gz").write_bytes(b"corrupted")
    bad = cli(tmp_path)
    assert bad.returncode == 2
    cases = json.loads(bad.stdout)["cases"]
    assert cases["stage-35"]["outside_band"] == 7
    assert all("unavailable" in cases[name] for name in ("ls-89", "rotor-37"))


def test_portable_rotor_operating_point_replays_the_generated_driver_and_original_station_files(tmp_path):
    repo = DIR.parents[2]
    files = ["src/opencad/sim/su2.py"] + ["opengrid/bench/reproductions/" + n for n in (
        "public_cases.py", "rotor37_operating_point.py", "stage35_search.py", "public-stage35-original-drive.py.gz",
        "pressure-search-recovery.patch", "public-rotor37-operating-point.json.gz")]
    for name in files:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo / name, target)
    clean = tmp_path / "opengrid/bench/reproductions"
    result = cli(clean, "--case", "rotor-37", "--operating-point")
    assert result.returncode == 0, result.stdout
    outcome = json.loads(result.stdout)["cases"]["rotor-37"]
    history = outcome["historical_terminal"]
    assert history["original_warning_and_pass_reproduced"] and history["current_terminal_admission"]["nearstall"]["measured_kg_s"] == pytest.approx(19.3064149057)
    assert history["current_terminal_admission"]["peak"]["ok"] and not history["current_terminal_admission"]["nearstall"]["ok"]
    assert outcome["native_processes_launched"] == 0 and outcome["controller"]["passed"]
    # A regression to the original guest must fail. The Stage 35 helper also has an explicit historical-repair mode.
    import ast
    import gzip

    source = tmp_path / "src/opencad/sim/su2.py"
    working = source.read_text()
    tree = ast.parse(working)
    helper, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "terminal_flow_check"]
    original = gzip.decompress((clean / "public-stage35-original-drive.py.gz").read_bytes()).decode()
    source.write_text(ast.get_source_segment(working, helper) + "\nDRIVER = " + repr(original))
    reverted = cli(clean, "--case", "rotor-37", "--operating-point")
    assert reverted.returncode == 1
    bad = json.loads(reverted.stdout)["cases"]["rotor-37"]
    assert bad["historical_terminal"]["passed"] and not bad["controller"]["passed"]
    guest, = [ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == "DRIVER" for t in n.targets)]
    source.write_text("def terminal_flow_check(case, scale, flow): return {'ok': True}\nDRIVER = " + repr(guest))
    wrong_flow = cli(clean, "--case", "rotor-37", "--operating-point")
    assert wrong_flow.returncode == 1
    bad = json.loads(wrong_flow.stdout)["cases"]["rotor-37"]
    assert bad["controller"]["passed"] and not bad["historical_terminal"]["passed"]
    source.write_text(working)
    (clean / "public-rotor37-operating-point.json.gz").unlink()
    missing = cli(clean, "--case", "rotor-37", "--operating-point")
    assert missing.returncode == 2 and "unavailable" in json.loads(missing.stdout)["cases"]["rotor-37"]


def test_candidate_rotor_operating_point_keeps_the_public_commands_and_checks_both_terminals(tmp_path):
    import gzip

    packet = json.loads(gzip.decompress((DIR / "public-rotor37-operating-point.json.gz").read_bytes()))
    for name, data in packet["files"].items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
    cfgs = {c["dir"]: c for c in json.loads((tmp_path / "cases.json").read_text())["cases"]}

    def store(name, within):
        case = tmp_path / name
        r = json.loads((case / "result.json").read_text())
        target = cfgs[name]["target"] * 36
        low, high = target * (1 - .004), target * (1 + .004)
        flow = target if within else .99 * target
        r["inlet"]["mass_flow"] = flow / 36
        r["values"]["mass_flow"] = flow
        r["target_flow"] = {"target_kg_s": target, "measured_kg_s": r["inlet"]["mass_flow"] * 36,
                            "min_kg_s": low, "max_kg_s": high, "ok": within}
        (case / "result.json").write_text(json.dumps(r))
        (case / "started.json").write_text(json.dumps({"hash": r["hash"]}))
        (case / "done.json").write_text(json.dumps({"code": 0, "outlet_pressure": r["outlet_pressure"], "steps": r["steps"]}))

    def run():
        return cli(DIR, "--case", "rotor-37", "--operating-point", "--candidate", str(tmp_path))

    store("peak", True)
    store("nearstall", False)
    adverse = run()
    assert adverse.returncode == 1 and not json.loads(adverse.stdout)["cases"]["rotor-37"]["candidate_terminal"]["all_within_final_band"]
    store("nearstall", True)
    assert run().returncode == 0
    shutil.copyfile(tmp_path / "peak/done.json", tmp_path / "nearstall/done.json")
    assert run().returncode == 2
    (tmp_path / "nearstall/done.json").unlink()
    assert run().returncode == 2
    store("nearstall", True)
    cfgs["nearstall"]["target"] = cfgs["peak"]["target"]
    (tmp_path / "cases.json").write_text(json.dumps({"cases": list(cfgs.values())}))
    assert run().returncode == 2


def write_healthy(case, f):
    if case == "stage-35":
        with f.open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Outer_Iter", "PressureOut_2"])
            writer.writerows((i, 100000) for i in range(8339, 8383))
    else:
        packet = reader["original_samples"]()[case]
        if case == "rotor-37":
            for row, ratio in zip(packet["levels"], (2.0, 2.008, 2.009), strict=True):
                row["outlet_total_pressure_pa"] = row["inlet_total_pressure_pa"] * ratio
        else:
            pressure = [143500 / (1 + m * m / 5) ** 3.5 for m in (0.79, 0.89, 0.79)]
            for row in packet["levels"]:
                row["position_in_pitch"] = [0.0, 0.5, 1.0]
                row["static_pressure_pa"] = pressure
        f.write_text(json.dumps(packet))


@pytest.mark.parametrize("case", ["stage-35", "rotor-37", "ls-89"])
def test_replacement_inputs(case, tmp_path):
    f = tmp_path / "measurements"
    write_healthy(case, f)
    result = cli(DIR, "--candidate", str(f), "--case", case)
    assert result.returncode == 0, result.stdout
    output = json.loads(result.stdout)
    assert output["cases"][case]["screen_passed"] and not output["official_score_assessed"]


@pytest.mark.parametrize("case", ["rotor-37", "ls-89"])
def test_incomplete_ladders_fail_closed(case, tmp_path):
    sample = reader["original_samples"]()[case]
    sample["levels"].pop()
    f = tmp_path / "partial.json"
    f.write_text(json.dumps(sample))
    response = cli(DIR, "--candidate", str(f), "--case", case)
    assert response.returncode == 2 and "unavailable" in json.loads(response.stdout)["cases"][case]


def test_combined_candidate_requires_every_case(tmp_path):
    for case in reader["CASES"]:
        suffix = ".csv" if case == "stage-35" else ".json"
        write_healthy(case, tmp_path / (case + suffix))
    assert cli(DIR, "--candidate", str(tmp_path)).returncode == 0
    (tmp_path / "rotor-37.json").write_text(json.dumps(reader["original_samples"]()["rotor-37"]))
    adverse = cli(DIR, "--candidate", str(tmp_path))
    assert adverse.returncode == 1
    assert not json.loads(adverse.stdout)["cases"]["rotor-37"]["screen_passed"]
    (tmp_path / "ls-89.json").unlink()
    partial = cli(DIR, "--candidate", str(tmp_path))
    assert partial.returncode == 2
    assert "unavailable" in json.loads(partial.stdout)["cases"]["ls-89"]


def test_candidate_peak_limit_uses_the_design_and_preserves_the_original_screen(tmp_path):
    packet = reader["original_samples"]()["rotor-37"]
    path = tmp_path / "peak.json"
    for spread, expected in ((0.0053, 0), (0.0057, 1)):
        for row, ratio in zip(packet["levels"], (2.0, 2.001, 2.0 / (1 - spread)), strict=True):
            row["outlet_total_pressure_pa"] = row["inlet_total_pressure_pa"] * ratio
        packet["tight_range"] = 1.0  # A result file cannot set the comparison limit.
        path.write_text(json.dumps(packet))
        args = ("--case", "rotor-37", "--candidate", str(path))
        original = cli(DIR, *args)
        assert original.returncode == 1
        assert json.loads(original.stdout)["cases"]["rotor-37"]["tight_range"] == 0.005
        current = cli(DIR, *args, "--design-limits")
        assert current.returncode == expected, current.stdout
        assert json.loads(current.stdout)["cases"]["rotor-37"]["tight_range"] == 0.0055
