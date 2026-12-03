"""Exercise the joint prospective gates, signed geometry and two-zone receipt binding."""

import copy
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from stage35_five_update import check, masked_probes, measure


def reference():
    return check.read_json(check.checked(HERE / "reference.json", check.REFERENCE))


def test_portable_masked_hub_pair_and_swapped_history(tmp_path):
    example = masked_probes.replay()
    original = example["probe_history"]["original"]
    corrected = example["probe_history"]["corrected"]
    assert example["reproduced_expected_probe_pair"]
    assert original["first_failed_update"] == 5
    assert original["terminal_probe_K"]["AP1"] == 99.62817148
    assert corrected["terminal_probe_K"] == {"AP1": 169.2767103, "AP2": 109.9544043, "AP3": 109.9407206}
    assert corrected["status"] == "pass"

    files = masked_probes.FIXTURE
    (tmp_path / "provenance.json").write_bytes((files / "provenance.json").read_bytes())
    (tmp_path / "original.csv").write_bytes((files / "corrected.csv").read_bytes())
    with pytest.raises(ValueError, match="misattributed file original.csv"):
        masked_probes.replay(tmp_path)


def test_masked_hub_sixth_update_preserves_the_pair_and_native_prefix():
    report = masked_probes.replay(sixth=True)
    assert report["probe_history"] == masked_probes.replay()["probe_history"]
    assert not report["matched_original_sixth_available"]
    sixth = report["corrected_sixth_update"]
    assert sixth["status"] == "pass" and sixth["accepted_updates_checked"] == 6
    assert sixth["terminal_probe_K"] == {"AP1": 166.3372434, "AP2": 105.4555091, "AP3": 107.9735128}


def example():
    ref = reference()["stock"]
    healthy = copy.deepcopy(ref["healthy"])
    base = {"T": 200.0, "P": 287.058 * 200, "RHO": 1.0, "U": 10.0, "V": 0.0, "W": 1.0, "K": 0.01, "OMEGA": 2.0}
    samples = {str(node): base.copy() for node in measure.PROBES}
    rotor = [{"Outer_Iter": i, **{f"AP{j}_{k}": v for j in range(1, 4) for k, v in base.items()}} for i in range(5)]
    planes = {
        k: {"absolute": v, "relative": v}
        for k, v in {"inlet": 20.0, "hub_leak1": 0.05, "mixout1": 20.05, "mixin2": 20.05, "outlet": 20.05}.items()
    }
    run = [
        {"Outer_Iter": i, **{var: planes[k]["absolute"] / n for k, (var, n) in check.STATIONS.items()}}
        for i in range(5)
    ]
    histories = {"history_0.csv": rotor, "run.csv": run}
    zones = [{"below_floor": 0, "minimum_K": 200.0, "invalid_rows": 0, "invalid_sst_rows": 0} for _ in range(2)]
    return ref, histories, zones, planes, samples, healthy


def test_healthy_and_warmer_with_four_failing_balances():
    args = example()
    assert check.compare(*args)["passed"]
    _, h, _, planes, _, _ = args
    for k, v in {"mixout1": 20.25, "mixin2": 20.0, "outlet": 20.15}.items():
        var, factor = check.STATIONS[k]
        planes[k] = {"absolute": v, "relative": v}
        h["run.csv"][-1][var] = v / factor
    result = check.compare(*args)
    assert result["row_one_AP1_gain_K"] > 0
    assert result["failed_checks"] == ["absolute_balance_" + k for k in ("mixing", "rotor", "stage", "stator")]
    assert result["signed_balance_fractions"]["mixing"] < 0 < result["signed_balance_fractions"]["stage"]


def test_retains_joint_failures_at_unmonitored_nodes_and_other_updates():
    args = example()
    _, h, zones, planes, _, healthy = args
    h["history_0.csv"][2].update(AP3_T=99.0, AP3_P=99.0 * 287.058)
    h["run.csv"][-1]["MassFlowIn_2[1]"] += 1.0
    zones[1]["below_floor"] = 1
    zones[0]["invalid_sst_rows"] = 1
    healthy["1049721"]["rho"] *= 1.00201
    outcome = check.compare(*args)
    assert outcome["failed_checks"] == sorted(
        [
            "probe_AP3_temperature_update_2",
            "stator_terminal_temperature",
            "rotor_positive_finite_state",
            "healthy_1049721_rho",
            "station_history_agreement_mixin2",
        ]
    )
    planes["inlet"]["relative"] = 0.0
    no_inlet = check.compare(*args)
    assert (
        "positive_plane_inlet" in no_inlet["failed_checks"]
        and "stator_terminal_temperature" in no_inlet["failed_checks"]
    )
    assert no_inlet["signed_balance_fractions"]["stage"] is None


def test_mixed_terminal_field_and_history_refused():
    args = example()
    args[4][str(measure.PROBES[1])]["RHO"] *= 1.05
    with pytest.raises(ValueError, match="terminal field and history disagree at AP2"):
        check.compare(*args)


def test_signed_median_dual_quadrature_and_rotating_grid():
    rows = np.zeros((4, 13))
    rows[:, :3] = [[0, 0, 1], [2, 0, 1], [2, 1, 1], [0, 1, 1]]
    rows[:, 3] = 2.0
    rows[:, 6] = [2.0, 4.0, 6.0, 8.0]
    rows[:, 12] = 0.25
    for face in ([[0, 1, 2, 3]], [[3, 2, 1, 0]]):
        flow = measure.signed_flow("inlet", 0, np.array(face), rows)
        assert flow == {"absolute": 360.0, "relative": 324.0}
        assert measure.signed_flow("outlet", 1, np.array(face), rows)["relative"] == 460.0
    rows[:, :3] = [[2, 0, 0], [2, 1, 0], [2, 1, 2], [2, 0, 2]]
    rows[:, 4:7] = [1.0, 0.0, 0.0]
    rows[:, 10:13] = [0.0, 0.0, 0.0]
    assert measure.signed_flow("hub_leak1", 0, np.array([[0, 1, 2, 3]]), rows)["relative"] == 72.0


def pin(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, data):
    path.write_text(json.dumps(data, sort_keys=True))


def synthetic_issue(root):
    # This tiny fixture exercises the prospective handback schema. Its delimited
    # histories and surface stubs do not qualify as native case data for measure().
    c = root / "case"
    c.mkdir()
    ref = reference()
    for name in ref["input_sha256"]:
        (c / name).write_text("distinct input fixture " + name)
    ref["input_sha256"] = {name: pin(c / name) for name in ref["input_sha256"]}
    elf, reg, role = "f" * 64, "a" * 64, "new-candidate"
    entry = {
        "role": role,
        "registration": reg,
        "elf_sha256": elf,
        "input_sha256": ref["input_sha256"],
        "wall_marker": "test",
    }
    dump(root / "entry.json", entry)
    dump(root / "exit.json", {"code": 0})
    dump(
        c / "observer.json", {"code": 0, "max_active_ranks": 8, "cpu_quota": 8, "memory_watchdog": {"triggered": None}}
    )
    dump(
        c / "wall-ranks.json",
        {
            "role": role,
            "native_exit": 0,
            "rank_processes": {
                str(i): {"pid": 50 + i, "executable_sha256": elf, "wall_marker": "test"} for i in range(8)
            },
        },
    )
    (c / "binary.sha256").write_text(elf + "  test-elf\n")
    log = ["Read flow solution from: initial.dat."] * 2 + ["Exit Success (SU2_CFD)"]
    for z in (0, 1):
        log.extend(
            [
                f"Space Numerical Integration ( Zone {z} )",
                "Roe (with entropy fix = 0.2) solver for the flow inviscid terms.",
                "Second order integration in space, with slope limiter.",
                "Scalar upwind solver for the turbulence model.",
                f"surface_flow_{z}.dat",
            ]
        )
    for i, node in enumerate(measure.PROBES, 1):
        for field in measure.PROBE_FIELDS:
            log.append(f"Probe AP{i}_{field} is using global point {node}, distance from target location is 0.")
    (c / "native.log").write_text("\n".join(log))
    for name in check.RETURNS:
        if name in check.HISTORIES:
            (c / name).write_text("Outer_Iter\n0\n1\n2\n3\n4\n")
        elif name.startswith("surface"):
            (c / name).write_bytes(b'TITLE = "Visualization of the solution"\n' + b" " * 1_000_000)
        else:
            (c / name).write_text("binary stand-in " + name)
    hashes = {n: pin(root / n) for n in check.CUSTODY if n != "receipt.json"}
    receipt = {
        "role": role,
        "registration": reg,
        "entry_sha256": hashes["entry.json"],
        "run_evidence_sha256": {k: v for k, v in hashes.items() if k != "entry.json"},
        "returned": {name: pin(c / name) for name in check.RETURNS},
        "histories": check.histories(c),
    }
    dump(root / "receipt.json", receipt)
    hashes["receipt.json"] = pin(root / "receipt.json")
    return ref, {
        "role": role,
        "elf_sha256": elf,
        "registration": reg,
        "input_sha256": ref["input_sha256"],
        "evidence_sha256": hashes,
    }


@pytest.mark.parametrize(
    "replacement,reason",
    [
        ("incoming", "misattributed file initial_1.dat"),
        ("receipt", "native return does not bind the issued arm"),
        ("mode", "issued and observed rank modes differ"),
        ("witness", "does not bind this log"),
        ("history", "different states"),
        ("surface", "misattributed file surface_flow_1.dat"),
        ("edition", "different incoming two-zone edition"),
    ],
)
def test_rejects_crossed_native_evidence(tmp_path, replacement, reason):
    root = tmp_path
    ref, packet = synthetic_issue(root)
    h, outputs = check.native_evidence(root, packet, ref)
    assert len(h["run.csv"]) == 5 and set(outputs) == set(check.RETURNS)
    c = root / "case"
    rec = check.read_json(root / "receipt.json")
    if replacement == "incoming":
        (c / "initial_1.dat").write_bytes((c / "initial_0.dat").read_bytes())
    elif replacement == "receipt":
        rec["entry_sha256"] = "b" * 64
    elif replacement == "witness":
        rec["run_evidence_sha256"]["case/observer.json"] = "b" * 64
    elif replacement == "mode":
        ranks = check.read_json(c / "wall-ranks.json")
        ranks["rank_processes"]["7"]["wall_marker"] = ""
        dump(c / "wall-ranks.json", ranks)
        packet["evidence_sha256"]["case/wall-ranks.json"] = rec["run_evidence_sha256"]["case/wall-ranks.json"] = pin(
            c / "wall-ranks.json"
        )
    elif replacement == "history":
        rec["histories"]["run.csv"][4]["Outer_Iter"] = 0
    elif replacement == "surface":
        with (c / "surface_flow_1.dat").open("ab") as f:
            f.write(b"x")
    elif replacement == "edition":
        packet["input_sha256"] = {**packet["input_sha256"], "initial_0.dat": "a" * 64}
    dump(root / "receipt.json", rec)
    packet["evidence_sha256"]["receipt.json"] = pin(root / "receipt.json")
    with pytest.raises(ValueError, match=reason):
        check.native_evidence(root, packet, ref)


@pytest.mark.parametrize(
    "change, expected",
    [
        ("issue", "independently sealed"),
        ("exit", "independently sealed"),
        ("role", "different Stage 72 method"),
        ("release", "different Stage 72 method"),
        ("staged-input", "prospectively bound input"),
        ("executable", "different Stage 72 executable"),
        ("wrong-mode", "different issued Stage 72 wall mode"),
    ],
)
def test_stage72_earlier_issue_format(tmp_path, monkeypatch, change, expected):
    """Keep the pre-return entry distinct from the archive made after the native run."""
    from stage35_five_update import edition72

    root = tmp_path / "one/two/three"
    run = root / "runs/on"
    run.mkdir(parents=True)
    (root / "build-02").mkdir()
    for name in ("METHOD.md", "issuer.py", "build-02/SU2_CFD"):
        (root / name).write_bytes(name.encode())
    dry = root / "../../../dry.json"
    dump(dry, {"sources": {"initial_0.dat": {"sha256": "d" * 64}}, "deck_sha256": {"run.cfg": "e" * 64}})
    files = {k: pin(root / k) for k in ("METHOD.md", "issuer.py", "build-02/SU2_CFD", "../../../dry.json")}
    dump(root / "release.json", {"files": files})
    monkeypatch.setattr(edition72, "RELEASE", pin(root / "release.json"))
    monkeypatch.setattr(edition72, "METHOD", files["METHOD.md"])
    elf = files["build-02/SU2_CFD"]
    reg = edition72.REGISTRATION
    packet = {
        "registration": reg,
        "role": "on",
        "elf_sha256": elf,
        "input_sha256": {"initial_0.dat": "d" * 64, "run.cfg": "e" * 64},
        "evidence_sha256": {"entry.json": edition72.ISSUED_ENTRY, "exit.json": "f" * 64},
    }
    anchor = copy.deepcopy(packet)
    entry = {
        "attempt": 72,
        "registration": reg,
        "method": edition72.METHOD,
        "release": edition72.RELEASE,
        "argv": ["S35_COUPLED_WALL=on", elf + " mode_watch.py on " + elf],
    }
    receipt = {"role": "on", "registration": reg, "method_sha256": entry["method"], "release_sha256": entry["release"]}

    def verify():
        return edition72.verify(run, packet, entry, receipt, anchor, check.checked, check.read_json, measure.need)

    assert verify() == "on"
    if change == "issue":
        packet["evidence_sha256"]["entry.json"] = "a" * 64
    elif change == "exit":
        packet["evidence_sha256"]["exit.json"] = "0" * 64
    elif change == "role":
        receipt["role"] = "off"
    elif change == "release":
        entry["release"] = "0" * 64
    elif change == "staged-input":
        anchor["input_sha256"]["run.cfg"] = packet["input_sha256"]["run.cfg"] = "0" * 64
    elif change == "executable":
        anchor["elf_sha256"] = packet["elf_sha256"] = "0" * 64
    else:
        entry["argv"][0] = "S35_COUPLED_WALL=off"
    with pytest.raises(ValueError, match=expected):
        verify()


def test_general_issue_cannot_claim_stage72_with_fresh_packet(tmp_path):
    from stage35_five_update import edition72

    ref, packet = synthetic_issue(tmp_path)
    packet["registration"] = edition72.REGISTRATION
    with pytest.raises(ValueError, match="different Stage 72 issue"):
        check.native_evidence(tmp_path, packet, ref)


def test_portable_original_probe_crossing_and_phase():
    import io

    window = check.original_probe_window(reference())
    result = check.probe_guard(
        io.StringIO(window["history_csv"]),
        incoming=window["incoming_probes"],
        stock_wall_velocity=window["wall_velocity_m_s"],
        verified_ids=True,
    )
    assert result["status"] == "fail" and result["accepted_rows_checked"] == 5
    assert result["last_healthy"]["outer_iteration"] == 3
    assert result["first_failure"]["phase"] == "accepted_native_history"
    assert result["first_failure"]["completed_updates"] == 5
    assert result["first_failure"]["failed_checks"] == {"AP1": ["below_temperature_floor"]}
    bound = result["post_setter_direction"]["AP1"]
    assert bound["status"] == "cannot_reach_floor" and 99.628 < bound["upper_K"] < 99.658
    assert bound["post_setter_upper_K"] < result["first_failure"]["probes"]["AP1"]["T"]
    plain = check.probe_guard(io.StringIO(window["history_csv"]))
    assert plain["first_failure"] == result["first_failure"]
    assert plain["post_setter_direction"]["AP1"]["status"] == "unavailable" and plain["native_point_ids"] is None
    assert "stator cells" in plain["unassessed_by_probes"]
    prefix = "".join(window["history_csv"].splitlines(keepends=True)[:5])
    healthy = check.probe_guard(io.StringIO(prefix))
    assert healthy["status"] == "pass" and healthy["first_failure"] is None
    assert healthy["last_healthy"]["completed_updates"] == 4 and not healthy["release_assessed"]


def test_probe_scope_roundoff_and_first_row_refusal():
    import csv
    import io

    window = check.original_probe_window(reference())
    reader = csv.reader(io.StringIO(window["history_csv"]), skipinitialspace=True)
    keys = [k.strip() for k in next(reader)]
    row = next(reader)

    def first(label, temp, iteration=0):
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(keys)
        data = dict(zip(keys, row, strict=True))
        data.update(Outer_Iter=iteration)
        data[label + "_T"] = temp
        data[label + "_P"] = str(287.058 * float(data[label + "_RHO"]) * float(temp))
        writer.writerow([data[k] for k in keys])
        stream.seek(0)
        return check.probe_guard(stream, stock_wall_velocity=window["wall_velocity_m_s"])

    early = first("AP2", "99.927000")
    assert early["last_healthy"] is None
    assert early["post_setter_direction"]["AP2"]["status"] == "unavailable"
    assert first("AP3", "100.00000")["status"] == "unavailable"
    with pytest.raises(ValueError, match="consecutive"):
        first("AP1", "250.00", 1)
    with pytest.raises(ValueError, match="missing or duplicate"):
        check.probe_guard(io.StringIO("Outer_Iter,AP1_T\n0,200\n"))
    # The mixed state between two positive-density, individually cold endpoints can be warm.
    cold = {"T": 99.95, "U": -60.0, "V": 0.0, "W": 0.0, "K": 0.0}
    other = {**cold, "U": 60.0}
    assert check.conservative_temperature_upper(cold, other, [-60.0, 0.0, 0.0])["status"] == "not_excluded_by_bound"
    # With the same imposed velocity and an exactly known endpoint on the floor, equality is admissible.
    at_floor = {**cold, "T": 100.0}
    assert (
        check.conservative_temperature_upper(at_floor, at_floor, [-60.0, 0.0, 0.0])["status"] == "not_excluded_by_bound"
    )
