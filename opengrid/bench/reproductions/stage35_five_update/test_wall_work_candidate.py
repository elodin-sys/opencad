import hashlib
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from stage35_five_update import wall_work_candidate as reader


def put(path, value):
    raw = (json.dumps(value) + "\n").encode()
    path.write_bytes(raw)
    return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest()}


def native_packet():
    default = reader.HERE / "wall-work-242-native-packet.json"
    path = Path(os.environ.get("OPENGRID_STAGE35_TWELVE_PACKET", default))
    data = json.loads(path.read_text())
    run = (path.parent / data["directory"]).resolve()
    if not (run / data["case"] / "restart_0.dat").exists():
        pytest.skip("Needs the full archived #242 native fields")
    return path, data, run


def test_compact_healthy_measurement_uses_candidate_trajectory_and_all_flow_planes():
    # This is an algebra/reader control. It is deliberately warmer than the experimental U1-to-U8 prefix.
    point = {"T": 300., "P": 300. * 287.058, "RHO": 1., "U": 0., "V": 0., "W": 0., "K": 0., "OMEGA": 1.}
    rotor = [{f"AP{i}_{key}": value for i in range(1,6) for key,value in point.items()} for _ in range(12)]
    for n, row in enumerate(rotor[:-1]):
        row["AP4_T"] = 301. + n
        row["AP4_P"] = row["AP4_T"] * 287.058
    through = 20.05
    master = {"MassFlowIn_1[1]": 20. / 36, "MassFlowOut_1[1]": through / 36,
              "MassFlowIn_2[1]": through / 46, "MassFlowOut_2[1]": through / 46,
              "TotalEnthalpyOut_1[1]": 330000., "TotalEntahalpyIn_2[1]": 330000.}
    histories = {"run.csv": [master]*12, "history_0.csv": rotor}
    zones = [{"below_floor": 0, "invalid_rows": 0, "invalid_sst_rows": 0, "minimum_K": 100.0} for _ in range(2)]
    planes = {"inlet": 20., "hub_leak1": .05, "mixout1": through, "mixin2": through, "outlet": through}
    spots = {str(gid):dict(point) for gid in (*reader.GIDS, *reader.measure.HEALTHY)}
    good = reader.science(histories, zones, planes, spots)
    assert good["passed"] and good["paired_stock_U12"] is None
    assert good["candidate"]["probes_K"]["2406669"][0] == 301.
    rotor[3]["AP5_T"] = 99.
    rotor[3]["AP5_P"] = 99. * 287.058
    miss = reader.science(histories, zones, planes, spots)
    assert not miss["passed"] and not miss["checks"]["thermal"]
    assert miss["candidate"]["first_observed_below_100K"] == {"update": 4, "sites_K": {"2406412": 99.}}
    rotor[3]["AP5_T"],rotor[3]["AP5_P"] = point["T"],point["P"]
    zones[0]["below_floor"] = 1
    assert not reader.science(histories,zones,planes,spots)["checks"]["thermal"]
    zones[0]["below_floor"] = 0
    planes["outlet"] += 0.1
    assert not reader.science(histories,zones,planes,spots)["checks"]["four_mass_balances"]


def test_witness_uses_declared_368_and_deployed_elf(tmp_path):
    elf = "a" * 64
    (tmp_path / "binary.sha256").write_text(elf+"  SU2_CFD\n")
    put(tmp_path/"observer.json", {"code":0, "max_active_ranks":368, "cpu_quota":368, "memory_watchdog":{"triggered":None}})
    ranks = {str(i):{"pid":i+20, "wall_marker":"", "executable_sha256":elf} for i in range(368)}
    put(tmp_path/"wall-ranks.json", {"role":"development", "rank_processes":ranks, "native_exit":0})
    reader.rank_witness(tmp_path,elf,368,"development","")
    with pytest.raises(ValueError, match="rank, role"):
        reader.rank_witness(tmp_path,elf,8,"development","")
    ranks["70"]["executable_sha256"] = "b"*64
    put(tmp_path/"wall-ranks.json", {"role":"development", "rank_processes":ranks, "native_exit":0})
    with pytest.raises(ValueError, match="executable"):
        reader.rank_witness(tmp_path,elf,368,"development","")


def test_archived_242_raw_native_api_and_new_style_receipt(tmp_path):
    path, packet, run = native_packet()
    observed = reader.verify(path, reader.HISTORICAL_PACKET)
    assert observed["packet_sha256"] == reader.HISTORICAL_PACKET
    assert observed["native_elf_sha256"] == "7c049375f60d03a2d8b7dd40dc4dc9c634f4a0e90201ec260b5f6e1b134457fe"
    assert observed["native_ranks"] == 8 and len(observed["terminal_sha256"]) == 7
    assert observed["issue_sha256"] == packet["issue"]["sha256"]
    assert observed["checks"] == {"thermal":False,"native_mass":True,"native_enthalpy":True,"four_mass_balances":False}
    assert observed["candidate"]["U12_full_volume_summaries"][0]["below_floor"] == 12
    assert observed["candidate"]["U12_signed_mass_balance_pct_inlet"]["stage"] == pytest.approx(2.484117754)

    # Test-only prospective-format records referring to the known native bytes exercise the ordinary new-return branch.
    packet["directory"] = str(run)
    issue = dict(role="on", registration="reader-control", ranks=8, wall_marker="blade1",
                 elf_sha256=observed["native_elf_sha256"], input_sha256=packet["input_sha256"])
    packet["issue"] = put(tmp_path/"issue.json", issue)
    receipt = dict(role=issue["role"], registration=issue["registration"], entry_sha256=packet["issue"]["sha256"],
                   returned=observed["terminal_sha256"], run_evidence_sha256={
                       "exit.json":packet["exit"]["sha256"], **{"case/"+k:v for k,v in packet["witness_sha256"].items()}})
    packet["receipt"] = put(tmp_path/"receipt.json", receipt)
    description = put(tmp_path/"trial.json",packet)
    measured = reader.verify(description["path"],description["sha256"])
    assert measured["checks"] == observed["checks"] and measured["candidate"] == observed["candidate"]
    assert measured["issue_sha256"] != observed["issue_sha256"]
    issue["input_sha256"]["initial_0.dat"] = "f"*64
    packet["issue"] = put(tmp_path/"issue.json",issue)
    receipt["entry_sha256"] = packet["issue"]["sha256"]
    packet["receipt"] = put(tmp_path/"receipt.json",receipt)
    description = put(tmp_path/"trial.json",packet)
    with pytest.raises(ValueError,match="Wrong original mesh, U0"):
        reader.verify(description["path"],description["sha256"])


def test_missing_or_changed_native_packet_is_an_input_error(tmp_path):
    with pytest.raises(OSError):
        reader.verify(tmp_path/"absent.json","0"*64)
    packet = put(tmp_path/"not-a-return.json",{})
    with pytest.raises(ValueError,match="changed or misattributed file"):
        reader.verify(packet["path"],"0"*64)
    with pytest.raises(ValueError,match="Incomplete"):
        reader.verify(packet["path"],packet["sha256"])


@pytest.fixture
def issued_242_decks(tmp_path):
    from zipfile import ZipFile
    manifest = json.loads((reader.HERE / "wall-work-242-native-packet.json").read_bytes())
    inputs = {}
    with ZipFile(reader.HERE / "wall-work-242-decks.zip") as archive:
        for name in reader.DECKS:
            raw = archive.read(name)
            assert hashlib.sha256(raw).hexdigest() == manifest["input_sha256"][name]
            path = tmp_path / name
            path.write_bytes(raw)
            inputs[name] = path
    return inputs


def set_options(path, **changes):
    # Preserve authentic marker definitions and all settings other than the ones under test.
    lines = [s for s in path.read_text().splitlines() if s.partition("=")[0].strip() not in changes]
    lines.extend(f"{key}= {value}" for key, value in changes.items())
    path.write_text("\n".join(lines) + "\n")


@pytest.mark.parametrize(("deck", "changes", "reason"), [
    ("run.cfg", {"RAMP_OUTLET": "YES", "RAMP_OUTLET_COEFF": "(90000, 10, 300)"}, "RAMP_OUTLET"),
    ("zone_2_warm.cfg", {"RAMP_OUTLET": "YES", "RAMP_OUTLET_COEFF": "(110000, 1, 8)"}, "RAMP_OUTLET"),
    ("run.cfg", {"RAMP_MOTION_FRAME": "YES", "RAMP_MOTION_FRAME_COEFF": "(0, 10, 300)"}, "RAMP_MOTION_FRAME"),
    ("zone_1_warm.cfg", {"RAMP_MOTION_FRAME": "YES", "RAMP_MOTION_FRAME_COEFF": "(1400, 1, 8)"}, "RAMP_MOTION_FRAME"),
    ("zone_1_warm.cfg", {"MOTION_ORIGIN": "0.02 0 0"}, "rotating-frame"),
    ("zone_1_warm.cfg", {"TRANSLATION_RATE": "0 0 1"}, "rotating-frame"),
    ("zone_1_warm.cfg", {"MARKER_SHROUD": "(shroud1)"}, "stationary walls"),
    ("run.cfg", {"TURBOMACHINERY_KIND": "CENTRIFUGAL AXIAL"}, "machine axis"),
    ("zone_1_warm.cfg", {"FREESTREAM_TURBULENCEINTENSITY": "0.05"}, "inlet turbulence"),
    ("run.cfg", {"FREESTREAM_TURB2LAMVISCRATIO": "5"}, "inlet turbulence"),
    ("zone_1_warm.cfg", {"INLET_INTERPOLATION_FUNCTION": "LINEAR_1D"}, "hub-profile mapping"),
    ("run.cfg", {"INLET_MATCHING_TOLERANCE": "0.001"}, "hub-profile mapping"),
])
def test_operating_changes_rejected_despite_identical_nominal_markers(issued_242_decks, deck, changes, reason):
    reader.verify_decks(issued_242_decks)
    set_options(issued_242_decks[deck], **changes)
    with pytest.raises(ValueError, match=reason):
        reader.verify_decks(issued_242_decks)


def test_equivalent_applied_schedules_and_changed_numerics_still_qualify(issued_242_decks):
    master = issued_242_decks["run.cfg"]
    set_options(master, RAMP_OUTLET="YES", RAMP_OUTLET_COEFF="(100000, 10, 300)",
                RAMP_MOTION_FRAME="YES", RAMP_MOTION_FRAME_COEFF="(1792.70796, 10, 300)",
                CFL_NUMBER="4", SLOPE_LIMITER_FLOW="BARTH_JESPERSEN")
    reader.verify_decks(issued_242_decks)
    # A disabled schedule ignores its coefficients. Both zones override the master for their applied physical condition.
    set_options(master, RAMP_OUTLET_COEFF="(90000, 10, 300)", RAMP_MOTION_FRAME_COEFF="(0, 10, 300)")
    set_options(issued_242_decks["zone_2_warm.cfg"], RAMP_OUTLET="NO")
    set_options(issued_242_decks["zone_1_warm.cfg"], RAMP_MOTION_FRAME="NO")
    reader.verify_decks(issued_242_decks)
