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
