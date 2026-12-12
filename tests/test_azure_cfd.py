import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from opencad.sim import azure_cfd, remote, runtime


def specimen(tmp_path):
    design = tmp_path / "design"
    design.mkdir()
    contract_path = design / "assembly.yaml"
    contract_path.write_text("name: test\n")
    step = design / "casing.step"
    step.write_text("ISO-10303-21;\n")
    contract = SimpleNamespace(parts=[SimpleNamespace(name="casing")], model_dump=lambda **_: {"parts": []})
    context = SimpleNamespace(name="sample", backend_id="build123d", design_dir=design,
                              results_dir=tmp_path / "results", contract_path=contract_path)
    geometry = SimpleNamespace(actx=context, contract=contract, step=lambda _: step, part_contract=lambda _: None)
    settings = {"azure_worker_image": "example/cfd@sha256:" + "a" * 64,
                "remote": "azure:eastus:Standard_HB368rs_v5", "azure_run_seconds": 60}
    sim = SimpleNamespace(id="cfd", solver="openfoam", settings=settings, cases=["test"],
                          levels=lambda: [SimpleNamespace(label="1")],
                          model_dump=lambda **_: {"settings": settings.copy()})
    return sim, geometry


def test_unconfigured_and_dry_runs_never_prepare_or_dispatch(tmp_path, monkeypatch):
    sim, geometry = specimen(tmp_path)
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    monkeypatch.delenv("OPENCAD_LOCAL_CFD", raising=False)
    sim.settings.pop("remote")
    monkeypatch.setattr(azure_cfd, "packet", lambda *args: pytest.fail("prepared CAD or CFD files"))
    monkeypatch.setattr(remote, "run_many", lambda *args: pytest.fail("launched Azure"))
    assert azure_cfd.dispatch(sim, [], geometry, {}, dry_run=True)["runs"][0]["label"] == "1"
    assert azure_cfd.dispatch(sim, [], geometry, {})["status"] == "unavailable"
    assert not geometry.actx.results_dir.exists()


def test_local_cfd_runs_the_adapter_and_never_azure(tmp_path, monkeypatch):
    from opencad.assembly import simulate

    sim, geometry = specimen(tmp_path)
    monkeypatch.setenv("OPENCAD_LOCAL_CFD", "1")
    monkeypatch.setattr(azure_cfd, "packet", lambda *args: pytest.fail("prepared an Azure packet"))
    monkeypatch.setattr(remote, "run_many", lambda *args: pytest.fail("launched Azure"))
    calls = []
    monkeypatch.setattr(simulate, "adapter", lambda solver: SimpleNamespace(run=lambda *a: calls.append(solver) or {"status": "ok"}))
    assert azure_cfd.dispatch(sim, [], geometry, {}, dry_run=True)["execution"] == "local" and not calls
    assert azure_cfd.dispatch(sim, [], geometry, {}) == {"status": "ok", "execution": "local"} and calls == ["openfoam"]


def test_packet_carries_source_backed_edge_tables(tmp_path):
    sim, geometry = specimen(tmp_path)
    source = geometry.actx.design_dir / "sources/rotor-elements.csv"
    source.parent.mkdir()
    source.write_text("percent_span_from_tip,inlet_thickness_cm,outlet_thickness_cm\n0,.02,.02\n100,.03,.03\n")
    sim.settings["edge_elements_csv"] = json.dumps({"rotor": "sources/rotor-elements.csv"})
    packet = tmp_path / "packet"
    packet.mkdir()
    azure_cfd.packet(packet, sim, [], geometry, {}, sim.settings["azure_worker_image"])
    request = json.loads((packet / "request.json").read_text())
    name = "design/sources/rotor-elements.csv"
    assert name in request["inputs"] and azure_cfd.file_sha(packet / name) == request["inputs"][name]


def test_packet_carries_the_boundary_stl(tmp_path):
    sim, geometry = specimen(tmp_path)
    geometry.contract.fluid_volumes = [SimpleNamespace(name="air", body="air")]
    stl = geometry.actx.results_dir / "boundaries" / "air.stl"
    stl.parent.mkdir(parents=True)
    stl.write_text("solid inlet\nendsolid inlet\n")
    packet = tmp_path / "packet"
    packet.mkdir()
    azure_cfd.packet(packet, sim, [], geometry, {}, sim.settings["azure_worker_image"])
    request = json.loads((packet / "request.json").read_text())
    name = "assembly/boundaries/air.stl"
    assert name in request["inputs"] and azure_cfd.file_sha(packet / name) == request["inputs"][name]


@pytest.mark.parametrize("outcome", ["success", "solver-failure", "cancelled"])
def test_cad_packet_and_compact_receipt_through_dispatch(tmp_path, monkeypatch, outcome):
    sim, geometry = specimen(tmp_path)

    def fake_remote(jobs, hosts):
        job, = jobs
        root = job["case_dir"]
        assert job["work_mount"] == "/opencad-job" and job["timeout"] == 60
        assert job["compact_handback"]["receipts"] == [azure_cfd.RECEIPT]
        assert "pull" not in job and job["compact_handback"]["native"] == []
        assert hosts == sim.settings["remote"]
        request = root / "request.json"
        assert azure_cfd.file_sha(request) == job["argv"][-1]
        manifest = json.loads(request.read_text())
        assert set(manifest["inputs"]) == {"design/assembly.yaml", "assembly/export/bodies/casing.step"}
        assert all(azure_cfd.file_sha(root / p) == sha for p, sha in manifest["inputs"].items())
        (root / "compact-handback.json").write_text('{"schema":1}')
        if outcome == "cancelled":
            return [{"code": 130, "error": "cancelled"}]
        (root / "compact-handback").mkdir()
        status = "ok" if outcome == "success" else "failed"
        (root / "compact-handback" / azure_cfd.RECEIPT).write_text(json.dumps(
            {"request_sha256": job["argv"][-1], "result": {"status": status, "observables": {}}}))
        return [{"code": 0 if status == "ok" else 1}]

    monkeypatch.setattr(remote, "run_many", fake_remote)
    result = azure_cfd.dispatch(sim, [], geometry, {})
    assert result["status"] == ("ok" if outcome == "success" else "failed")
    output = Path(result["azure"]["evidence_dir"])
    assert (output / "compact-handback.json").is_file()
    assert list(output.parent.iterdir()) == [output]
    assert not list(output.rglob("*.step")) and not list(output.rglob("*.su2"))


def test_guest_runtime_refuses_wrong_mount_and_core_count(tmp_path):
    with runtime.azure_guest(tmp_path, "marker", "digest", 368):
        assert runtime.detect() == "azure-guest"
        assert runtime.has_image("marker") and not runtime.has_image("other")
        with pytest.raises(ValueError, match="single native case mount"):
            runtime.run("marker", [], mounts={tmp_path: "/wrong"}, workdir="/wrong")
        with pytest.raises(ValueError, match="wrong CPU count"):
            runtime.run("marker", [], mounts={tmp_path: "/case"}, workdir="/case", cpus=2)
    assert runtime._AZURE_GUEST is None


def test_keyboard_interrupt_retains_compact_teardown_manifest(tmp_path, monkeypatch):
    sim, geometry = specimen(tmp_path)

    def fake_remote(jobs, hosts):
        root = jobs[0]["case_dir"]
        (root / "compact-handback.json").write_text('{"outcome":"cancelled"}')
        (root / "monitor.jsonl").write_text('{"phase":"complete"}\n')
        raise KeyboardInterrupt

    monkeypatch.setattr(remote, "run_many", fake_remote)
    with pytest.raises(KeyboardInterrupt):
        azure_cfd.dispatch(sim, [], geometry, {})
    evidence, = (geometry.actx.results_dir / "sim/cfd/azure").iterdir()
    assert json.loads((evidence / "compact-handback.json").read_text())["outcome"] == "cancelled"
    assert json.loads((evidence / "monitor-tail.jsonl").read_text())["phase"] == "complete"


def test_receipts_keep_the_launchers_failure_evidence_within_the_durable_limit(tmp_path, monkeypatch):
    from opencad.sim import remote_artifact_guest

    def request(name):
        root = tmp_path / name
        (root / "diagnostics").mkdir(parents=True)
        (root / "remote.json").write_text('{"code": 124}')
        (root / "diagnostics" / "serial-2.log").write_bytes(b"Kernel panic\n")
        (root / "diagnostics" / "watchdog-1.json").write_text('{"facts": "kernel BUG"}')
        return root

    destination = tmp_path / "azure"
    destination.mkdir()
    stored = azure_cfd.keep_receipts(request("request-nq6m71r2"), destination, "a" * 64)
    assert stored.name == "a" * 64 + "-nq6m71r2" and json.loads((stored / "remote.json").read_text())["code"] == 124
    assert (stored / "diagnostics" / "serial-2.log").read_bytes() == b"Kernel panic\n"
    assert json.loads((stored / "diagnostics" / "watchdog-1.json").read_text())["facts"] == "kernel BUG"
    monkeypatch.setattr(remote_artifact_guest, "DURABLE_LIMIT", 40)  # remote.json and the console tail fit, the facts do not
    stored = azure_cfd.keep_receipts(request("request-small"), destination, "b" * 64)
    assert sorted(p.name for p in (stored / "diagnostics").iterdir()) == ["serial-2.log"]


def test_guest_reconstructs_the_real_study_recipe_and_checks_input_hashes(tmp_path, monkeypatch):
    from opencad.assembly import AsmCtx, simulate
    from opencad.sim.cli import simulation

    ctx = AsmCtx.load("ls-89", backend="build123d")
    geom = simulate.Geometry(ctx)
    sim = simulation(ctx.contract, "cascadeRans", "MUR43", sets=[
        'azure_retain=["assembly/sim/cascadeRans/restart.dat"]',
        'azure_restore=[{"name":"restart.dat","sha256":"' + "a" * 64 + '","bytes":25}]',
        'azure_archive={"account":"privateexample","container":"data"}',
    ])
    assert azure_cfd.evidence_option(sim.settings, "azure_retain", []) == ["assembly/sim/cascadeRans/restart.dat"]
    assert azure_cfd.evidence_option(sim.settings, "azure_restore", [])[0]["bytes"] == 25
    assert azure_cfd.evidence_option(sim.settings, "azure_archive", None)["container"] == "data"
    obs = [row for row in ctx.contract.observables if row.id in sim.outputs]
    cases = {row.id: row for row in ctx.contract.operating_cases}
    monkeypatch.setattr(geom, "step", lambda body: tmp_path / "unavailable-step")
    monkeypatch.setattr(azure_cfd.os, "sched_getaffinity", lambda _: set(range(368)), raising=False)
    monkeypatch.delenv("OPENCAD_REMOTE", raising=False)
    request = azure_cfd.packet(tmp_path, sim, obs, geom, cases, "registry/su2@sha256:" + "a" * 64)

    def adapter(solver):
        assert solver == "su2"

        def run(study, observables, issued, operating):
            assert runtime.detect() == "azure-guest" and study.settings["processes"] == 368
            assert study.cases == ["MUR43"] and "remote" not in study.settings
            assert issued.actx.design_dir == tmp_path / "design" and issued.actx.name == ctx.name
            assert operating["MUR43"].values and [row.id for row in observables] == [row.id for row in obs]
            return {"status": "ok"}

        return SimpleNamespace(run=run)

    monkeypatch.setattr(simulate, "adapter", adapter)
    assert azure_cfd.execute(tmp_path, request) == {"status": "ok"}
    (tmp_path / "design/assembly.yaml").write_text("changed")
    with pytest.raises(ValueError, match="differs from the request"):
        azure_cfd.execute(tmp_path, request)


def test_a_run_states_its_own_positive_time_limit():
    assert azure_cfd.run_seconds({"azure_run_seconds": 7200}) == 7200
    for settings in ({}, {"azure_run_seconds": 0}, {"azure_run_seconds": 60.5}, {"azure_run_seconds": "60"}):
        with pytest.raises(ValueError, match="azure_run_seconds"):
            azure_cfd.run_seconds(settings)


def test_nonfinite_values_are_explicitly_removed_from_json_receipts():
    value, count = azure_cfd.json_safe({"good": 1.0, "bad": [float("nan"), float("inf")], "tuple": (2.0,)})
    assert count == 2 and value == {"good": 1.0, "bad": [None, None], "tuple": [2.0]}
    json.dumps(value, allow_nan=False)


def test_azure_auto_parses_all_approved_capacity_pools():
    specs = remote.parse_specs("azure:auto")
    regions = [s.region for s in specs]
    assert "eastus" in regions and "southcentralus" in regions
    assert all(s.size == remote.AZURE_SIZE for s in specs)


def test_remote_run_many_aborts_sweep_on_failure_and_abort_file(tmp_path, monkeypatch):
    import threading
    import time

    started = threading.Event()
    cancelled_seen = []

    def fake_run(job, spec, cancel):
        idx = job["idx"]
        if idx == 0:
            started.wait(timeout=2.0)
            return {"code": 1, "error": "target_above_choke", "log": str(job["log"])}
        started.set()
        for _ in range(40):
            if cancel.is_set():
                cancelled_seen.append(idx)
                return {"code": 130, "error": "cancelled", "log": str(job["log"])}
            time.sleep(0.05)
        return {"code": 0, "log": str(job["log"])}

    monkeypatch.setattr(remote, "_capacity", lambda spec: 2)
    monkeypatch.setattr(remote, "_run_job", fake_run)
    jobs = [{"idx": i, "case_dir": tmp_path, "image": "img", "log": tmp_path / f"{i}.log"} for i in range(2)]
    out = remote.run_many(jobs, "azure:eastus:Standard_HB368rs_v5", abort_on_failure=True)
    assert out[0]["code"] == 1 and out[1]["code"] == 130 and cancelled_seen == [1]
    assert "target_above_choke" in out[1].get("abort_reason", "")

    # Abort file kill-switch test
    kill = tmp_path / "ABORT"
    seen_abort = []

    def fake_run_wait(job, spec, cancel):
        if job["idx"] == 0:
            time.sleep(0.1)
            kill.write_text("stop")
        for _ in range(60):
            if cancel.is_set():
                seen_abort.append(job["idx"])
                return {"code": 130, "error": "cancelled", "log": str(job["log"])}
            time.sleep(0.05)
        return {"code": 0, "log": str(job["log"])}

    monkeypatch.setattr(remote, "_run_job", fake_run_wait)
    out2 = remote.run_many(jobs, "azure:eastus:Standard_HB368rs_v5", abort_file=kill)
    assert all(r["code"] == 130 for r in out2) and sorted(seen_abort) == [0, 1]


def test_parallel_su2_fanout_merges_three_levels_and_aborts_on_choked_target(tmp_path, monkeypatch):
    from opencad.schemas import ObservableSpec, OperatingCase, Simulation

    sim_stub, geometry = specimen(tmp_path)
    img = "opencadhpc65eca3.azurecr.io/cfd-worker-su2@sha256:" + "b" * 64
    sim = Simulation(
        id="stageRans",
        physics="cfd_compressible",
        solver="su2",
        cases=["choke", "peak"],
        bodies=["casing"],
        refinement=[1.0, 0.8, 0.64],
        outputs=["massFlowChoke", "pressureRatioPeak"],
        settings={
            "passage": "stage",
            "remote": "azure:eastus:Standard_HB368rs_v5,azure:southcentralus:Standard_HB368rs_v5",
            "azure_worker_image": img,
            "azure_run_seconds": 3600,
        },
    )
    obs = [
        ObservableSpec(id="massFlowChoke", quantity="mass_flow", unit="kg/s", simulation="stageRans", case="choke", body="casing"),
        ObservableSpec(id="pressureRatioPeak", quantity="total_pressure_ratio", unit="-", simulation="stageRans", case="peak", body="casing"),
    ]
    cases = {
        "choke": OperatingCase(id="choke", description="choke", values={}),
        "peak": OperatingCase(id="peak", description="peak", values={}),
    }
    vals = {
        ("1", "choke"): 20.73, ("0.8", "choke"): 20.75, ("0.64", "choke"): 20.76,
        ("1", "peak"): 1.80, ("0.8", "peak"): 1.82, ("0.64", "peak"): 1.83,
    }
    cells = {"1": 3_580_000, "0.8": 6_840_000, "0.64": 13_550_000}

    def fake_run_many(jobs, hosts, *, abort_on_failure=False, should_abort=None, abort_file=None):
        assert len(jobs) == 6 and abort_on_failure is True
        outcomes = []
        for job in jobs:
            root = job["case_dir"]
            req = json.loads((root / "request.json").read_text())
            lv = str(req["simulation"]["refinement"][0])
            lbl = "1" if lv == "1.0" else lv
            cid = req["case_ids"][0]
            oid = "massFlowChoke" if cid == "choke" else "pressureRatioPeak"
            qty = "mass_flow" if cid == "choke" else "total_pressure_ratio"
            val = vals[(lbl, cid)]
            res = {
                "status": "ok",
                "solver": {"name": "su2", "image": img, "runtime": "azure-guest", "digest": img},
                "method_identity": {"image": img.split("@")[0]},
                "model": "SU2",
                "assumptions": [],
                "meshes": [{"label": lbl, "cells": cells[lbl]}],
                "runs": [{
                    "case": cid, "level": float(lbl), "label": lbl, "cells": cells[lbl],
                    "status": "ok", "iterations": 4000, "values": {qty: val},
                    "numerical": {qty: {"u_iteration": 1e-4, "drift": 1e-5}},
                    "boundary_mass_conservation": {"relative_balance": 1e-4},
                }],
                "observables": {oid: {"status": "ok", "value": val, "unit": "-", "case": cid, "u_iteration": 1e-4}},
                "errors": [],
                "conservation": {"mass_balance": {"value": 1e-4, "tolerance": 0.005, "ok": True}},
            }
            (root / "compact-handback.json").write_text('{"schema":1}')
            (root / "compact-handback").mkdir()
            (root / "compact-handback" / azure_cfd.RECEIPT).write_text(
                json.dumps({"request_sha256": job["argv"][-1], "result": res})
            )
            out = {"code": 0, "log": str(job["log"])}
            assert should_abort(out) is None
            outcomes.append(out)
        return outcomes

    monkeypatch.setattr(remote, "run_many", fake_run_many)
    merged = azure_cfd.dispatch(sim, obs, geometry, cases)
    assert merged["status"] == "ok" and merged["azure"]["parallel"] == "cases"
    assert len(merged["meshes"]) == 3 and len(merged["runs"]) == 6
    assert merged["observables"]["massFlowChoke"]["levels"] == [20.73, 20.75, 20.76]
    assert merged["observables"]["massFlowChoke"]["resolved"] is True
    assert merged["observables"]["pressureRatioPeak"]["levels"] == [1.80, 1.82, 1.83]

    # Verify target_above_choke triggers immediate sweep abort
    def fake_abort(jobs, hosts, *, abort_on_failure=False, should_abort=None, abort_file=None):
        root = jobs[0]["case_dir"]
        res = {"status": "ok", "runs": [{"status": "failed", "unresolved": {"reason": "target_above_choke", "last_attempted_pa": 95948.0}}]}
        (root / "compact-handback.json").write_text('{"schema":1}')
        (root / "compact-handback").mkdir()
        (root / "compact-handback" / azure_cfd.RECEIPT).write_text(
            json.dumps({"request_sha256": jobs[0]["argv"][-1], "result": res})
        )
        why = should_abort({"code": 0, "log": str(jobs[0]["log"])})
        assert why is not None and "target_above_choke" in why
        return [{"code": 0, "log": str(jobs[0]["log"])}] + [{"code": 130, "abort_reason": why, "log": str(j["log"])} for j in jobs[1:]]

    monkeypatch.setattr(remote, "run_many", fake_abort)
    aborted = azure_cfd.dispatch(sim, obs, geometry, cases)
    assert aborted["status"] == "failed" and aborted["azure"]["aborted"] is True
    assert "target_above_choke" in aborted["azure"]["abort_reason"]


def test_su2_drive_has_choked_target_early_abort_and_pressure_floor():
    from opencad.sim import su2

    assert "target_above_choke" in su2.DRIVER
    assert "p_floor = max(1000.0, 0.25 * c[\"p_start\"])" in su2.DRIVER



def test_parallel_openfoam_fanout_runs_one_job_per_case_and_merges(tmp_path, monkeypatch):
    from opencad.schemas import ObservableSpec, OperatingCase, Simulation

    _, geometry = specimen(tmp_path)
    img = "opencadhpc65eca3.azurecr.io/cfd-worker-openfoam@sha256:" + "c" * 64
    settings = {"mesher": "cfmesh", "remote": "azure:auto", "azure_worker_image": img, "azure_run_seconds": 3600}
    sim = Simulation(id="cfd", physics="cfd_steady", solver="openfoam", cases=["C1", "C2"], bodies=["casing"], refinement=[1.0],
                     outputs=["riseC1", "riseC2"], settings=settings)
    obs = [ObservableSpec(id=f"rise{c}", quantity="pressure_rise", unit="Pa", simulation="cfd", case=c) for c in ("C1", "C2")]
    cases = {c: OperatingCase(id=c, description=c, values={}) for c in ("C1", "C2")}

    def fake_run_many(jobs, hosts, *, abort_on_failure=False, should_abort=None, abort_file=None):
        assert len(jobs) == 2
        outcomes = []
        for job in jobs:
            root = job["case_dir"]
            req = json.loads((root / "request.json").read_text())
            cid, = req["case_ids"]
            assert req["simulation"]["cases"] == [cid] and req["simulation"]["outputs"] == [f"rise{cid}"]
            res = {"status": "ok", "solver": {"name": "openfoam", "image": img}, "model": "steady MRF", "assumptions": ["a"],
                   "runs": [{"case": cid, "label": "1", "mesher": "cfmesh", "mesh_ok": True}], "errors": [],
                   "observables": {f"rise{cid}": {"status": "ok", "value": 100.0 if cid == "C1" else 200.0, "case": cid}},
                   "conservation": {"mass_balance": {"value": 1e-4 if cid == "C1" else 3e-4, "tolerance": 0.01, "ok": True}}}
            (root / "compact-handback").mkdir()
            (root / "compact-handback" / azure_cfd.RECEIPT).write_text(json.dumps({"request_sha256": job["argv"][-1], "result": res}))
            outcomes.append({"code": 0, "log": str(job["log"])})
        return outcomes

    monkeypatch.setattr(remote, "run_many", fake_run_many)
    merged = azure_cfd.dispatch(sim, obs, geometry, cases)
    assert merged["status"] == "ok" and merged["azure"]["parallel"] == "cases" and len(merged["azure"]["jobs"]) == 2
    assert merged["observables"]["riseC1"]["value"] == 100.0 and merged["observables"]["riseC2"]["value"] == 200.0
    assert merged["conservation"]["mass_balance"]["value"] == 3e-4 and merged["conservation"]["mass_balance"]["ok"]
    assert [r["case"] for r in merged["runs"]] == ["C1", "C2"] and merged["refinement"] is None
    # a ladder, or a single case, stays one job
    assert azure_cfd._parallel_units(sim.model_copy(update={"refinement": [1.0, 0.7]}), obs, cases, restore=[], retain=[]) is None
    assert azure_cfd._parallel_units(sim.model_copy(update={"cases": ["C1"]}), obs, cases, restore=[], retain=[]) is None
    monkeypatch.setenv("OPENCAD_AZURE_PARALLEL", "off")
    assert azure_cfd._parallel_units(sim, obs, cases, restore=[], retain=[]) is None
