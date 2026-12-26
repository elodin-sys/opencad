from opencad.sim import calculix, remote


def _deck(nodes: int) -> list[str]:
    return ["*NODE, NSET=NALL", *(f"{i}, 0, 0, {i}" for i in range(1, nodes + 1)), "*STEP", "*END STEP"]


def _solver(seen: list) -> object:
    def run_many(jobs, spec, **_kw):
        seen.append((jobs[0], spec))
        (jobs[0]["case_dir"] / "job.dat").write_text("solved")
        jobs[0]["log"].write_text("Job finished")
        return [{"code": 0, "runtime": "remote", "image": jobs[0]["image"], "digest": "d", "command": "ccx", "host": {"region": "eastus", "size": "HB", "vm": "v"}}]

    return run_many


def test_a_deck_too_big_for_this_host_goes_to_azure(tmp_path, monkeypatch):
    seen: list = []
    monkeypatch.setattr(calculix, "FEA_MEMORY_CAP_GB", 8.0)
    monkeypatch.setenv("OPENCAD_FEA_HOSTS", "azure:eastus:Standard_HB368rs_v5")
    monkeypatch.setattr(calculix, "_needed_gb", lambda nodes: 0.1 * nodes)
    monkeypatch.setattr(remote, "run_many", _solver(seen))
    out = calculix.run_ccx(tmp_path, _deck(100), solver="pardiso", memory="40G")
    job, spec = seen[0]
    assert out["ok"] and out["host"]["region"] == "eastus" and spec.startswith("azure:eastus")
    assert job["exclude"] == ["job.inp"] and "job.dat" in job["pull"] and "ccx -i job" in (tmp_path / "run.sh").read_text()


def test_a_small_deck_or_no_host_stays_here(tmp_path, monkeypatch):
    seen: list = []
    calls: list = []
    monkeypatch.setattr(calculix, "FEA_MEMORY_CAP_GB", 8.0)
    monkeypatch.setattr(remote, "run_many", _solver(seen))
    from opencad.sim import runtime

    def run(image, argv, *, mounts, log, **_kw):
        calls.append(image)
        (next(iter(mounts)) / "job.dat").write_text("solved")
        log.write_text("Job finished")
        return {"code": 0}

    monkeypatch.setattr(runtime, "run", run)
    monkeypatch.setenv("OPENCAD_FEA_HOSTS", "azure:eastus:Standard_HB368rs_v5")
    assert calculix.run_ccx(tmp_path / "a", _deck(10), solver="pardiso")["ok"]
    monkeypatch.delenv("OPENCAD_FEA_HOSTS")
    monkeypatch.setattr(calculix, "_needed_gb", lambda nodes: 99.0)
    assert calculix.run_ccx(tmp_path / "b", _deck(10), solver="pardiso")["ok"]
    assert len(calls) == 2 and not seen
