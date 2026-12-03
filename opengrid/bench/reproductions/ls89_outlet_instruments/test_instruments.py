import hashlib
import json
import runpy
from pathlib import Path

import pytest
import yaml

HERE = Path(__file__).resolve().parent
CHECK = runpy.run_path(str(HERE / "check.py"))


def manufactured(mach):
    pressure = 143500 / (1 + .2 * .84**2)**3.5
    levels = [{"cells": n, "level": q, "position_in_pitch": [0, 1], "static_pressure_pa": [pressure, pressure]}
              for n, q in zip((100, 300, 800), ("1", "0.8", "0.64"))]
    packet = {"case": "ls-89", "condition": "MUR43", "levels": levels}
    observations = {"paper_sha256": CHECK["PAPER_SHA"], "pitch_positions": list(range(24)), "mach": [mach] * 24,
                    "graphical_mach_radius": [.00001] * 24}
    return packet, observations


def test_graphic_and_lab_decisions_are_distinct():
    for mach, outside, below, above in ((.84, 0, 0, 0), (.844, 0, 0, 0), (.81, 24, 24, 0), (.88, 24, 0, 24)):
        answer = CHECK["marginal_range"](*manufactured(mach))
        for row in answer["levels"].values():
            assert row["graphic_only_outside"] == (0 if mach == .84 else 24)
            assert (row["instrument_outside"], len(row["below_Mach_range_taps"]),
                    len(row["above_Mach_range_taps"])) == (outside, below, above)
    packet, obs = manufactured(.84)
    packet["levels"].pop()
    with pytest.raises(ValueError, match="ladder"):
        CHECK["marginal_range"](packet, obs)


def test_original_authenticated_indices(capsys):
    assert CHECK["main"]([]) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["official_score_assessed"] and not report["campaign_admission_assessed"]
    for row in report["levels"].values():
        assert (row["graphic_only_outside"], row["instrument_outside"]) == (10, 6)
        assert len(row["below_Mach_range_taps"]) == 1 and len(row["above_Mach_range_taps"]) == 5
        assert sorted(row["below_Mach_range_taps"] + row["above_Mach_range_taps"]) == [6, 7, 8, 15, 16, 24]


def test_selected_native_campaign_role_and_substitution(tmp_path, monkeypatch, capsys):
    import sys
    sys.path.insert(0, str(HERE.parent))
    import campaign_qualification as gate

    def put(name, data):
        p = tmp_path/name
        p.write_text(json.dumps(data))
        return {"path": name, "sha256": gate.sha(p)}

    pin = lambda text: hashlib.sha256(text.encode()).hexdigest()
    plan = {"reader": "outlet-station", "origins": {}}
    received = {"inputs": {"measurements": "measurements.json"}, "origins": {}, "files": {}}
    found = CHECK["PUBLIC"]["original_samples"]()["ls-89"]
    measurements = put("measurements.json", found)
    received["files"][measurements["path"]] = measurements["sha256"]
    components = {"reducer": pin("manufactured mapper"), "solver": pin("manufactured solver")}
    for row in found["levels"]:
        q = row["level"]
        native = put(f"native-{q}", {"manufactured": q})
        reduction = put(f"reduced-{q}", row)
        received["files"].update({p["path"]: p["sha256"] for p in (native, reduction)})
        issued = put(f"issue-{q}", {"occurrence": q, "settings": pin("deck "+q)})
        returned = put(f"return-{q}", {"occurrence": q, **components, "raw": native["sha256"], "data": reduction["sha256"]})
        plan["origins"][q] = {"issue_id_field": ["occurrence"], "return_issue_field": ["occurrence"], "component": "solver",
                              "implementation_field": ["solver"], "settings_field": ["settings"], "settings_sha256": pin("deck "+q),
                              "output_field": ["data"], "native_source_field": ["raw"], "reducer_field": ["reducer"],
                              "reducer_component": "reducer"}
        received["origins"][q] = {"issue": issued, "return": returned, "native_output": reduction["path"], "native_source": native["path"]}

    evidence = gate.readers.run_control(gate.readers.CONTROLS["ls-89"]["outlet-station"], received["inputs"], tmp_path)["evidence"]
    received["measurement_sha256"] = gate.measurement_sha256(evidence)
    machine = {"production": {"components": components}, "controls": {"outlet-station": {"repair": plan}}}
    release = put("plan.json", {"schema": "opengrid.campaign-short-release/1", "machines": {"ls-89": machine}})
    review = put("received.json", {"schema": "opengrid.campaign-short-return/1", "release_sha256": release["sha256"],
                                   "machines": {"ls-89": {"outlet-station": {"repair": received}}}})
    log = tmp_path/"registrations.yaml"
    log.write_text(yaml.safe_dump({"entries": [
        {"campaign_short_release": {"path": str(tmp_path/release["path"]), "sha256": release["sha256"]}},
        {"campaign_short_return": {"path": str(tmp_path/review["path"]), "sha256": review["sha256"], "release_sha256": release["sha256"]}}
    ]}))
    authority = gate.authority
    monkeypatch.setattr(gate, "authority", lambda p: authority(p, log))
    args = ["--campaign-release", release["sha256"], "--role", "repair"]
    assert CHECK["main"](args) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["source"]["verified_historic_graphic_status"] == "failed"
    assert set(out["source"]["sources"]) == {"1", "0.8", "0.64"}
    (tmp_path/"native-0.64").write_bytes(b"substituted")
    assert CHECK["main"](args) == 2
    assert "Changed file" in json.loads(capsys.readouterr().out)["unavailable"]
