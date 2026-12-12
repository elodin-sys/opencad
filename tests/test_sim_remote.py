"""Remote solver orchestration with every external command and network request stubbed."""

import base64
import hashlib
import io
import json
import shlex
import socket
import subprocess
import threading
import time
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import pytest

from opencad.schemas import Simulation
from opencad.sim import cli, remote


@pytest.fixture(autouse=True)
def no_external_commands_or_network(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail(f"unexpected external command or network request: {args!r}")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setenv("OPENCAD_REMOTE_HOME", str(tmp_path / "remote-home"))
    monkeypatch.delenv("OPENCAD_REMOTE_KEEP", raising=False)


def test_spec_parsing_one_several_and_spot():
    one = remote.parse_specs("azure:eastus:Standard_HB368rs_v5")
    assert len(one) == 1
    assert (one[0].provider, one[0].region, one[0].size, one[0].spot) == (
        "azure", "eastus", "Standard_HB368rs_v5", False,
    )
    specs = remote.parse_specs("azure:eastus:Standard_HB368rs_v5,azure:southcentralus:Standard_HB368rs_v5:spot")
    assert len(specs) == 2
    assert specs[1].region == "southcentralus" and specs[1].size == "Standard_HB368rs_v5" and specs[1].spot


@pytest.mark.parametrize("spec", ["", "azure:eastus", "aws:eastus:large", "azure::large",
                                  "azure:eastus:", "azure:eastus:large:other", "azure:eastus:large:spot:extra", "azure:eastus:Standard_unsupported"])
def test_invalid_specs_fail_before_external_commands(spec):
    with pytest.raises(ValueError):
        remote.parse_specs(spec)


def _job(tmp_path, *, image="opencfd/openfoam-default:2412", timeout=3600):
    case = tmp_path / "case-one"
    case.mkdir()
    (case / "system").mkdir()
    (case / "system" / "controlDict").write_text("application simpleFoam;\n")
    return {"case_dir": case, "image": image, "argv": ["bash", "-lc", "echo 'two words'; ./Allrun"],
            "cpus": 368, "memory": "32g", "timeout": timeout, "log": case / "container.log", "pull": [], "exclude": []}


@pytest.fixture
def cloud_setup(monkeypatch, tmp_path):
    """Keep provisioning policy visible while replacing host prerequisites with fixtures."""
    key = tmp_path / "test_ed25519"
    key.write_text("test-private-key")
    key.with_suffix(".pub").write_text("ssh-ed25519 test-public-key")
    monkeypatch.setattr(remote, "_key", lambda: key)
    monkeypatch.setattr(remote, "_prepare_region", lambda region: {
        "group": f"rg-opencad-{region}", "vnet": "opencad-vnet", "subnet": "opencad-subnet", "nsg": "opencad-nsg",
    })
    monkeypatch.setattr(remote, "_cores", lambda region, size: 368)
    monkeypatch.setattr(remote, "_gallery_image", lambda region: "test-gallery-image-version")
    monkeypatch.setattr(remote, "_ready", lambda host, cancel: None)
    monkeypatch.setattr(remote, "_pause", lambda cancel, seconds: None)


class FakeCloud:
    def __init__(self, monkeypatch, *, code=0, poll_error=False):
        self.az_calls = []
        self.ssh_calls = []
        self.transfers = []
        self.cloud_init = []
        self.polls = 0
        self.code = code
        self.poll_error = poll_error
        self.digest = "opencfd/openfoam-default@sha256:" + "a" * 64
        monkeypatch.setattr(remote, "_az", self.az)
        monkeypatch.setattr(remote, "_ssh", self.ssh)
        monkeypatch.setattr(remote, "_rsync", self.rsync)

    def az(self, *args):
        self.az_calls.append(args)
        if args[:2] == ("vm", "create"):
            self.cloud_init.append(Path(args[args.index("--custom-data") + 1]).read_text())
            return {"publicIpAddress": "192.0.2.9", "id": "/subscriptions/test/virtualMachines/job"}
        if args[:3] == ("network", "nic", "show"):
            return {"id": "/subscriptions/test/networkInterfaces/jobVMNic",
                    "ipConfigurations": [{"publicIPAddress": {"id": "/subscriptions/test/publicIPAddresses/job-ip"}}]}
        if args[:3] == ("acr", "credential", "show"):
            return {"username": "registry-user", "passwords": [{"value": "super-secret-password"}]}
        return {}

    def ssh(self, host, command, *, input=None, timeout=120):
        self.ssh_calls.append({"host": host, "command": command, "input": input, "timeout": timeout})
        if command.startswith("python3 -c "):
            self.polls += 1
            if self.poll_error and self.polls == 1:
                raise RuntimeError("SSH connection reset")
            done = {"code": self.code, "seconds": 71.0, "started": 100.0, "ended": 171.0}
            return json.dumps({"done": done if self.polls >= 2 else None,
                               "progress": "Time = 1000", "latest": "1000"})
        if command.startswith("sudo docker run --rm "):
            nonce, cores = shlex.split(command)[-2:]
            return f"solver image ready\nOPENCAD_AZURE_CPU_PROBE {nonce} {cores}\n"
        if "docker image inspect" in command:
            return json.dumps({"RepoDigests": [self.digest], "Id": "sha256:" + "b" * 64})
        if "docker logs" in command:
            return "solver stdout\nEnd\n"
        return ""

    def rsync(self, host, local, directory, *, pull=False, include=(), exclude=(), timeout=1800):
        self.transfers.append({"host": host, "local": local, "directory": directory, "pull": pull,
                               "include": list(include), "exclude": list(exclude), "timeout": timeout,
                               "ssh_before": [call["command"] for call in self.ssh_calls]})


def _monitor_phases(job):
    rows = (job["case_dir"] / "monitor.jsonl").read_text().splitlines()
    return [json.loads(row)["snapshot"].get("phase") for row in rows]


def test_job_lifecycle_spot_vm_upload_run_poll_pull_provenance_and_delete(monkeypatch, tmp_path, cloud_setup, capsys):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path)
    spec = "azure:eastus:Standard_HB368rs_v5:spot"
    result = remote.run_many([job], spec)[0]
    assert result["code"] == 0 and result["runtime"] == "remote"
    assert result["image"] == job["image"] and result["digest"] == cloud.digest and result["seconds"] == 71.0
    assert result["host"]["provider"] == "azure" and result["host"]["region"] == "eastus"
    assert result["host"]["size"] == "Standard_HB368rs_v5" and result["host"]["image"] == "test-gallery-image-version"
    assert result["host"]["provision_s"] >= 0 and result["host"]["wall_s"] >= result["host"]["provision_s"]
    create = next(c for c in cloud.az_calls if c[:2] == ("vm", "create"))
    expected = {"--size": "Standard_HB368rs_v5", "--location": "eastus", "--image": "test-gallery-image-version",
                "--os-disk-size-gb": "256", "--os-disk-delete-option": "Delete", "--nic-delete-option": "Delete",
                "--public-ip-sku": "Standard", "--priority": "Spot", "--eviction-policy": "Delete"}
    assert {k: create[create.index(k) + 1] for k in expected} == expected
    assert "opencad=job" in create and "case=case-one" in create
    ip = json.dumps({"id": "/subscriptions/test/publicIPAddresses/job-ip", "properties": {"deleteOption": "Delete"}})
    assert any(f"properties.ipConfigurations[0].properties.publicIPAddress={ip}" in c for c in cloud.az_calls)
    command = shlex.split(result["command"])
    assert result["host"]["container_cores"] == 368
    assert command[:3] == ["docker", "run", "-d"] and "--cpus" not in command
    for flag, value in {"--name": "case-one", "-m": "32g", "--shm-size": "16g",
                        "-v": "/data/case-one:/case", "-w": "/case"}.items():
        assert command[command.index(flag) + 1] == value
    assert command[command.index(cloud.digest) + 1:] == [
        "/bin/sh", "-c", remote._AZURE_JOB_GUARD, "opencad-azure-job", "368", *job["argv"],
    ]
    runner = next(c for c in cloud.ssh_calls if "systemd-run" in c["command"])
    assert "remote-start.json" in runner["input"] and "remote-done.json" in runner["input"]
    quiet = next(i for i, c in enumerate(cloud.ssh_calls) if c["command"] == remote.QUIET)
    assert quiet < cloud.ssh_calls.index(runner) and "apt-daily-upgrade.timer" in remote.QUIET and "nrconf{restart} = 'l'" in remote.QUIET
    assert cloud.polls == 2
    assert capsys.readouterr().out.count("Time = 1000") == 2
    upload, download = cloud.transfers
    assert not upload["pull"] and upload["directory"] == "/data/case-one" and upload["local"] == job["case_dir"]
    before = upload["ssh_before"]
    pull = before.index(f"sudo docker pull {job['image']}")
    inspect = next(i for i, command in enumerate(before) if command.startswith("sudo docker image inspect "))
    probe, = [i for i, command in enumerate(before) if command.startswith("sudo docker run --rm ")]
    assert pull < inspect < probe
    probe_args = shlex.split(before[probe])
    assert probe_args[:5] == ["sudo", "docker", "run", "--rm", cloud.digest]
    assert probe_args[5:10] == command[command.index(cloud.digest) + 1:][:5]
    assert probe_args[10:12] == ["printf", "\\nOPENCAD_AZURE_CPU_PROBE %s %s\\n"]
    assert len(probe_args[-2]) == 32 and probe_args[-1] == "368"
    assert next(call["timeout"] for call in cloud.ssh_calls if call["command"] == before[probe]) == 60
    assert _monitor_phases(job)[:5] == ["provision", "boot", "image", "upload", "startup"]
    assert {"processor*", "log.*", "*.log"} <= set(upload["exclude"])
    assert download["pull"] and download["local"] == job["case_dir"]
    assert {"log.*", "*.json", "*.csv", "*.dat", "postProcessing/***", "constant/polyMesh/***", "/1000/***"} <= set(download["include"])
    assert download["exclude"] == ["processor*"]
    assert job["log"].read_text() == "solver stdout\nEnd\n"
    metadata = json.loads((job["case_dir"] / "remote.json").read_text())
    assert metadata["cores"] == metadata["container_cores"] == 368
    assert metadata["spec"] == spec and metadata["code"] == 0 and metadata["digest"] == cloud.digest
    assert metadata["size"] == "Standard_HB368rs_v5" and metadata["region"] == "eastus"
    deletes = [c for c in cloud.az_calls if c[:2] == ("vm", "delete")]
    assert len(deletes) == 1 and result["host"]["vm"] in deletes[0]


def test_vm_is_deleted_when_upload_raises(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)

    def broken_upload(*args, **kwargs):
        raise RuntimeError("rsync upload failed")

    monkeypatch.setattr(remote, "_rsync", broken_upload)
    job = _job(tmp_path)
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 2 and "rsync upload failed" in result["error"]
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)
    assert json.loads((job["case_dir"] / "remote.json").read_text())["code"] == 2


@pytest.mark.parametrize("solver_code", [0, 137])
def test_managed_job_returns_exact_receipt_without_any_pull(monkeypatch, tmp_path, cloud_setup, solver_code):
    cloud = FakeCloud(monkeypatch, code=solver_code)
    job = _job(tmp_path)
    job.update(compact_handback={"receipts": ["receipt.json"]}, work_mount="/opencad-job", pull=["*"])
    payload = b'{"result":"observed"}'

    def transfer(host, request, **limits):
        assert request == {"operation": "collect", "directory": "/data/case-one", "receipts": ["receipt.json"], "native": []}
        assert limits["limit"] == 16 * 1024**2 and not any(c[:2] == ("vm", "delete") for c in cloud.az_calls)
        return {"files": {"receipt.json": {"kind": "receipt", "status": "present", "bytes": len(payload),
                                           "sha256": hashlib.sha256(payload).hexdigest(), "data": base64.b64encode(payload).decode()}}}

    monkeypatch.setattr(remote, "_poll_compact", lambda host, directory: {"done": {"code": solver_code, "seconds": 1.0}})
    monkeypatch.setattr(remote, "_artifact_transport", transfer)
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == solver_code and result["compact_handback"]["native_exit"] == solver_code
    assert result["compact_handback"]["status"] == "complete"
    assert "/data/case-one:/opencad-job" in result["command"] and "-w /opencad-job" in result["command"]
    assert not any(t["pull"] for t in cloud.transfers)
    assert not any("docker logs" in c["command"] for c in cloud.ssh_calls)
    assert (job["case_dir"] / "compact-handback" / "receipt.json").read_bytes() == payload
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)
    # a solver that exited and reported its code explains itself: no console capture, no disk snapshot
    assert "failure_evidence" not in result and not any(c[:2] == ("snapshot", "create") for c in cloud.az_calls)


def test_managed_cancel_stops_writer_then_collects_and_deletes(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path)
    job["compact_handback"] = {"receipts": ["receipt.json"]}
    cancel = threading.Event()

    def pause(event, seconds):
        if event.is_set():
            raise remote._Cancelled("requested cancel")

    def poll(host, directory):
        cancel.set()
        return {"done": None, "progress": "solver running"}

    def transfer(host, request, **limits):
        assert any("systemctl stop opencad-case-one-" in c["command"] for c in cloud.ssh_calls)
        assert not any(c[:2] == ("vm", "delete") for c in cloud.az_calls) and limits["timeout"] <= 120
        return {"files": {"receipt.json": {"kind": "receipt", "status": "missing"}}}

    monkeypatch.setattr(remote, "_pause", pause)
    monkeypatch.setattr(remote, "_poll_compact", poll)
    monkeypatch.setattr(remote, "_artifact_transport", transfer)
    spec = remote.parse_specs("azure:eastus:Standard_HB368rs_v5")[0]
    result = remote._run_job(job, spec, cancel)
    assert result["code"] == 130 and result["compact_handback"]["outcome"] == "cancelled"
    assert result["compact_handback"]["status"] == "incomplete" and result["compact_handback"]["native_exit"] is None
    assert not any(t["pull"] for t in cloud.transfers) and any(c[:2] == ("vm", "delete") for c in cloud.az_calls)
    assert "failure_evidence" not in result and not any(c[:2] == ("snapshot", "create") for c in cloud.az_calls)


def test_managed_restore_is_before_launch_and_a_failure_still_deletes(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path)
    job["compact_handback"] = {"receipts": ["receipt.json"],
                               "archive": {"account": "example123", "container": "private-archive"},
                               "restore": [{"name": "seed.dat", "bytes": 10, "sha256": "0" * 64}]}
    order = []

    def preflight(az, config):
        assert not cloud.az_calls
        order.append("preflight")

    def restore(transport, az, directory, config):
        assert cloud.transfers and all("systemd-run" not in c["command"] for c in cloud.ssh_calls)
        order.append(directory)
        raise ValueError("stored seed failed its SHA-256")

    monkeypatch.setattr(remote.remote_artifacts, "preflight", preflight)
    monkeypatch.setattr(remote.remote_artifacts, "restore", restore)
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 2 and "failed its SHA-256" in result["error"]
    assert order == ["preflight", "/data/case-one"]
    assert not any(t["pull"] for t in cloud.transfers) and any(c[:2] == ("vm", "delete") for c in cloud.az_calls)


def test_managed_keep_is_refused_before_contacting_azure(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    monkeypatch.setenv("OPENCAD_REMOTE_KEEP", "1")
    job = _job(tmp_path)
    job["compact_handback"] = {"receipts": ["receipt.json"]}
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 2 and "require VM teardown" in result["error"] and not cloud.az_calls


def test_definitive_quota_denial_is_not_retried(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)

    def az(*args):
        if args[:2] == ("vm", "create"):
            cloud.az_calls.append(args)
            raise RuntimeError("QuotaExceeded: approved standardHBv5Family Cores quota is zero")
        return cloud.az(*args)

    monkeypatch.setattr(remote, "_az", az)
    result = remote.run_many([_job(tmp_path)], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 2 and "QuotaExceeded" in result["error"]
    assert len([call for call in cloud.az_calls if call[:2] == ("vm", "create")]) == 1


def test_cleanup_failure_is_reported_in_result_and_provenance(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)

    def az(*args):
        if args[:2] == ("vm", "delete"):
            raise RuntimeError("Azure deletion rejected")
        return cloud.az(*args)

    monkeypatch.setattr(remote, "_az", az)
    job = _job(tmp_path)
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 2 and "Azure deletion rejected" in result["cleanup_error"]
    assert "Azure deletion rejected" in json.loads((job["case_dir"] / "remote.json").read_text())["cleanup_error"]


@pytest.mark.parametrize("image,login_count", [("opencfd/openfoam-default:2412", 0),
                                             ("opencadhpc65eca3.azurecr.io/su2:8.5.0-amd64", 1)])
def test_registry_login_only_for_azurecr_and_password_only_on_stdin(monkeypatch, tmp_path, cloud_setup, image, login_count):
    cloud = FakeCloud(monkeypatch)
    result = remote.run_many([_job(tmp_path, image=image)], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 0
    logins = [c for c in cloud.ssh_calls if "docker login" in c["command"]]
    assert len(logins) == login_count
    assert len([c for c in cloud.az_calls if c[:3] == ("acr", "credential", "show")]) == login_count
    if logins:
        assert logins[0]["input"] == "super-secret-password\n"
        assert "--password-stdin" in logins[0]["command"]
        assert "opencadhpc65eca3.azurecr.io" in logins[0]["command"]
    assert all("super-secret-password" not in c["command"] for c in cloud.ssh_calls)
    assert "super-secret-password" not in json.dumps(result)


@pytest.mark.parametrize("code", [124, 137])
def test_solver_timeout_and_out_of_memory_codes_survive_pull_and_cleanup(monkeypatch, tmp_path, cloud_setup, code):
    cloud = FakeCloud(monkeypatch, code=code)
    job = _job(tmp_path)
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == code
    assert json.loads((job["case_dir"] / "remote.json").read_text())["code"] == code
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)


def test_ssh_drop_retries_poll_and_still_collects_results(monkeypatch, tmp_path, cloud_setup, capsys):
    cloud = FakeCloud(monkeypatch, poll_error=True)
    result = remote.run_many([_job(tmp_path)], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 0 and cloud.polls == 2
    assert "SSH retry" in capsys.readouterr().out


def test_keep_environment_retains_vm(monkeypatch, tmp_path, cloud_setup):
    monkeypatch.setenv("OPENCAD_REMOTE_KEEP", "1")
    cloud = FakeCloud(monkeypatch)
    result = remote.run_many([_job(tmp_path)], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 0
    assert not any("delete" in c[:3] for c in cloud.az_calls)


def test_custom_pull_and_exclusions_are_used(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path)
    job.update(pull=["history.csv", "restart/***"], exclude=["processor*", "private/***"])
    assert remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]["code"] == 0
    download = cloud.transfers[-1]
    assert download["include"] == job["pull"] and download["exclude"] == job["exclude"]


def test_rsync_retries_transient_ssh_failure_before_disposable_vm_cleanup(monkeypatch, tmp_path):
    calls = []

    def command(argv, **kwargs):
        calls.append(argv)
        if len(calls) < 3:
            raise RuntimeError("rsync: Timeout, server not responding")
        return ""

    monkeypatch.setattr(remote, "_command", command)
    monkeypatch.setattr(remote, "_ssh_args", lambda: ["ssh", "-i", "test-key"])
    monkeypatch.setattr(remote.time, "sleep", lambda seconds: None)
    remote._rsync("192.0.2.9", tmp_path, "/data/case", pull=True, include=["*.json"])
    assert len(calls) == 3 and calls[-1][-2].startswith("azureuser@192.0.2.9:")


def test_timeout_when_done_marker_never_arrives_kills_container_and_deletes_vm(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    elapsed = [0.0]
    monkeypatch.setattr(remote.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(remote, "_pause", lambda cancel, seconds: elapsed.__setitem__(0, elapsed[0] + seconds))
    monkeypatch.setattr(remote, "_poll", lambda host, directory: {"done": None, "progress": "still running", "latest": None})
    result = remote.run_many([_job(tmp_path, timeout=1)], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 124 and result["seconds"] == 1
    assert any("docker kill case-one" in c["command"] for c in cloud.ssh_calls)
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)


def test_hard_watchdog_pulls_diagnostics_kills_container_and_deletes_vm(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    elapsed = [0.0]
    monkeypatch.setattr(remote.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(remote, "_pause", lambda cancel, seconds: elapsed.__setitem__(0, elapsed[0] + seconds))

    def poll(host, directory):
        if any("docker kill case-one" in call["command"] for call in cloud.ssh_calls):
            return {"done": {"code": 137, "seconds": elapsed[0]}, "progress": "killed", "latest": None}
        return {
            "done": None,
            "phase": "solver",
            "case": "choke",
            "config": "start.cfg",
            "progress": "Begin Solver",
            "iteration": None,
            "history_rows": 0,
            "latest": None,
            "container": {"status": "running", "cpu": "17600%"},
            "files": {"history": {"size": 900, "mtime": 1}, "log": {"size": 1000, "mtime": 1}},
            "checkpoints": ["choke/restart.dat"],
        }

    monkeypatch.setattr(remote, "_poll", poll)
    job = _job(tmp_path, timeout=3600)
    job["watchdog"] = {"warning_s": 1, "first_iteration_s": 2, "no_progress_s": 2, "preprocess_s": 2, "consecutive": 2}
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 124 and "no first solver iteration" in result["error"]
    assert Path(result["diagnostics"]).is_file()
    assert any("docker kill case-one" in call["command"] for call in cloud.ssh_calls)
    diagnostic_pull = next(t for t in cloud.transfers if t["pull"] and "choke/restart.dat" in t["include"])
    assert "*/history.csv" in diagnostic_pull["include"]
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)
    assert json.loads((job["case_dir"] / "remote.json").read_text())["watchdog"]["reason"].startswith("watchdog:")


def test_watchdog_abort_ends_the_job_when_the_kill_fails_on_a_rebooted_vm(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    elapsed = [0.0]
    monkeypatch.setattr(remote.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(remote, "_pause", lambda cancel, seconds: elapsed.__setitem__(0, elapsed[0] + seconds))
    ssh = cloud.ssh

    def failing_kill(host, command, *, input=None, timeout=120):
        if "docker kill" in command:
            cloud.ssh_calls.append({"host": host, "command": command, "input": input, "timeout": timeout})
            raise RuntimeError("Error response from daemon: container case-one is not running")
        return ssh(host, command, input=input, timeout=timeout)

    monkeypatch.setattr(remote, "_ssh", failing_kill)
    monkeypatch.setattr(remote, "_poll", lambda host, directory: {
        "done": None, "phase": "solver", "case": "peak", "config": "start.cfg", "progress": "Begin Solver",
        "iteration": None, "history_rows": 0, "latest": None, "container": {"status": "exited", "cpu": "0%"},
        "files": {"history": {"size": 900, "mtime": 1}, "log": {"size": 1000, "mtime": 1}}, "checkpoints": []})
    job = _job(tmp_path, timeout=320_000)
    job["watchdog"] = {"warning_s": 1, "first_iteration_s": 2, "no_progress_s": 2, "preprocess_s": 2, "consecutive": 2}
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 124 and result["error"].startswith("watchdog:")
    assert elapsed[0] < 2 * remote.FINALIZE_SECONDS + 10 * remote.POLL_SECONDS
    assert "not running" in json.loads(Path(result["diagnostics"]).read_text())["kill_error"]
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)


def test_foreground_cancellation_captures_diagnostics_before_vm_cleanup(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    cancel = threading.Event()

    def pause(event, seconds):
        if event.is_set():
            raise remote._Cancelled("remote jobs cancelled")

    def poll(host, directory):
        cancel.set()
        return {
            "done": None, "phase": "solver", "case": "peak", "iteration": 10, "history_rows": 10,
            "progress": "iteration 10", "latest": None, "container": {"status": "running"},
            "files": {"history": {"size": 1000, "mtime": 2}}, "checkpoints": [],
        }

    monkeypatch.setattr(remote, "_pause", pause)
    monkeypatch.setattr(remote, "_poll", poll)
    job = _job(tmp_path)
    result = remote._run_job(job, remote.parse_specs("azure:eastus:Standard_HB368rs_v5")[0], cancel)
    assert result["code"] == 130 and Path(result["diagnostics"]).is_file()
    assert any(t["pull"] and "*/history.csv" in t["include"] for t in cloud.transfers)
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)


def test_keyboard_interrupt_deletes_job_vm(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)

    def interrupt_upload(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(remote, "_rsync", interrupt_upload)
    with pytest.raises(KeyboardInterrupt):
        remote.run_many([_job(tmp_path)], "azure:eastus:Standard_HB368rs_v5")
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)


def test_interrupt_cancels_other_threads_before_run_many_returns(monkeypatch):
    barrier = threading.Barrier(2)
    cancelled = threading.Event()

    def run_job(job, spec, cancel):
        barrier.wait(timeout=2)
        if job["index"] == 0:
            raise KeyboardInterrupt
        assert cancel.wait(2), "another worker must be signalled on interruption"
        cancelled.set()
        return {"code": 130}

    monkeypatch.setattr(remote, "_run_job", run_job)
    monkeypatch.setattr(remote, "_capacity", lambda spec: 2)
    with pytest.raises(KeyboardInterrupt):
        remote.run_many([{"index": 0}, {"index": 1}], "azure:eastus:Standard_HB368rs_v5")
    assert cancelled.is_set()


def test_remote_poll_selects_latest_time_numerically_and_reads_last_log_line(tmp_path):
    for name in ["9", "1000", "900", "1.1e3", "constant", "postProcessing", "NaN"]:
        (tmp_path / name).mkdir()
    (tmp_path / "log.solver").write_text("iteration 1\niteration 2\n")
    output = io.StringIO()
    with redirect_stdout(output):
        exec(compile(remote._POLL.replace("DIRECTORY", repr(str(tmp_path))), "<remote-poll>", "exec"), {})  # noqa: S102 -- trusted module script
    snapshot = json.loads(output.getvalue())
    assert {k: snapshot[k] for k in ("done", "progress", "latest")} == {
        "done": None, "progress": "iteration 2", "latest": "1.1e3",
    }
    assert snapshot["phase"] == "preprocess"
    assert snapshot["files"]["log"]["path"] == "log.solver"
    assert snapshot["container"] == {} and snapshot["ranks"] == 0


@pytest.mark.parametrize("multizone", [False, True])
def test_remote_poll_reads_su2s_counting_iteration_not_its_time_iteration(tmp_path, multizone):
    # a steady single zone counts in Inner_Iter, a multizone run in Outer_Iter; Time_Iter, the first column, stays 0
    (tmp_path / "peak").mkdir()
    rows = "".join(f"0,{i if multizone else 0},{0 if multizone else i},{-7.5 - i * 1e-3},20.5\n" for i in range(1235))
    (tmp_path / "peak" / "history.csv").write_text('"Time_Iter","Outer_Iter","Inner_Iter","rms[Rho]","MassFlowIn_1"\n' + rows)
    output = io.StringIO()
    with redirect_stdout(output):
        exec(compile(remote._POLL.replace("DIRECTORY", repr(str(tmp_path))), "<remote-poll>", "exec"), {})  # noqa: S102 -- trusted module script
    snapshot = json.loads(output.getvalue())
    assert snapshot["iteration"] == 1234.0 and snapshot["history_rows"] == 1234 and snapshot["phase"] == "solver"
    assert snapshot["metrics"]["MassFlowIn_1"] == 20.5


def test_regional_setup_is_cached_and_ssh_rule_allows_only_controller_ip(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(remote, "_az", lambda *args: calls.append(args) or {})
    monkeypatch.setattr(remote, "_key", lambda: tmp_path / "key")
    monkeypatch.setattr(remote, "_public_ip", lambda: "198.51.100.42")
    remote._prepare_region.cache_clear()
    try:
        first = remote._prepare_region("eastus")
        assert remote._prepare_region("eastus") == first
        assert first["group"] == "rg-opencad-eastus"
        assert len([c for c in calls if c[:2] == ("group", "create")]) == 1
        rules = [c for c in calls if c[:4] == ("network", "nsg", "rule", "create")]
        allow = next(c for c in rules if c[c.index("--access") + 1] == "Allow")
        assert allow[allow.index("--source-address-prefixes") + 1] == "198.51.100.42/32"
        assert allow[allow.index("--destination-port-ranges") + 1] == "22"
        assert any(c[c.index("--access") + 1] == "Deny" for c in rules)
    finally:
        remote._prepare_region.cache_clear()


def test_regional_setup_waits_while_another_process_sets_up_the_same_region(monkeypatch, tmp_path):
    import fcntl

    calls = []
    monkeypatch.setattr(remote, "_az", lambda *args: calls.append(args) or {})
    monkeypatch.setattr(remote, "_key", lambda: tmp_path / "key")
    monkeypatch.setattr(remote, "_public_ip", lambda: "198.51.100.42")
    home = tmp_path / "remote-home"
    home.mkdir()
    remote._prepare_region.cache_clear()
    try:
        with open(home / "region-eastus.lock", "w") as other:  # a second open file conflicts as another process's would
            fcntl.flock(other, fcntl.LOCK_EX)
            setup = threading.Thread(target=remote._prepare_region, args=("eastus",))
            setup.start()
            time.sleep(0.3)
            assert not calls and setup.is_alive()
        setup.join(5)
        assert not setup.is_alive() and len([c for c in calls if c[:4] == ("network", "nsg", "rule", "create")]) == 2
    finally:
        remote._prepare_region.cache_clear()


def test_sku_core_count_is_cached_once_per_region(monkeypatch):
    calls = []

    def az(*args):
        calls.append(args)
        return json.dumps([{"name": "Standard_HB368rs_v5", "capabilities": [{"name": "vCPUs", "value": "368"}]},
                           {"name": "test-capped-sku", "capabilities": [
                               {"name": "vCPUs", "value": "368"}, {"name": "vCPUsAvailable", "value": "96"}]}])

    monkeypatch.setattr(remote, "_az", az)
    remote._skus.cache_clear()
    try:
        assert remote._cores("eastus", "Standard_HB368rs_v5") == 368
        assert remote._cores("eastus", "test-capped-sku") == 96
        assert len(calls) == 1 and calls[0][:2] == ("vm", "list-skus")
    finally:
        remote._skus.cache_clear()


@pytest.mark.parametrize("mode,expected", [("success", 0), ("wait-timeout", 124), ("start-timeout", 124),
                                           ("oom", 137), ("diagnostics-timeout", 0), ("inspect-timeout", 0)])
def test_remote_wrapper_writes_done_markers_even_when_diagnostics_fail(monkeypatch, tmp_path, mode, expected):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        if (argv[:2] == ["docker", "run"] and mode == "start-timeout"
                or argv[:2] == ["docker", "wait"] and mode == "wait-timeout"
                or argv[:2] == ["docker", "inspect"] and mode == "inspect-timeout"
                or mode == "diagnostics-timeout" and (argv[:2] == ["docker", "logs"] or argv[0] == "chown")):
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout", 1))
        if argv[:2] == ["docker", "inspect"]:
            return SimpleNamespace(stdout="true\n" if mode == "oom" else "false\n")
        return SimpleNamespace(stdout="0\n")

    monkeypatch.setattr(subprocess, "run", run)
    config = {"directory": str(tmp_path), "name": "test-case", "command": ["docker", "run", "-d", "solver"], "timeout": 1}
    script = remote._RUNNER.replace("CONFIG", repr(json.dumps(config)))
    exec(compile(script, "<remote-runner>", "exec"), {})  # noqa: S102 -- trusted module script; subprocess fully stubbed
    done = json.loads((tmp_path / "remote-done.json").read_text())
    assert done["code"] == expected and done["seconds"] >= 0 and done["ended"] >= done["started"]
    assert json.loads((tmp_path / "remote-start.json").read_text())["started"] == done["started"]
    if expected == 124:
        assert any(argv[:2] == ["docker", "kill"] for argv, _ in calls)


def test_a_restarted_runner_waits_on_its_container_instead_of_starting_a_second(monkeypatch, tmp_path):
    calls, state = [], {"container": False}

    def run(argv, **kwargs):
        calls.append(argv)
        if argv[:2] == ["docker", "inspect"] and "{{.State.Status}}" in argv:
            return SimpleNamespace(returncode=0 if state["container"] else 1, stdout="running\n" if state["container"] else "")
        if argv[:2] == ["docker", "run"]:
            state["container"] = True
        if argv[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=0, stdout="false\n")
        return SimpleNamespace(returncode=0, stdout="0\n")

    monkeypatch.setattr(subprocess, "run", run)
    config = {"directory": str(tmp_path), "name": "level-1", "command": ["docker", "run", "-d", "--name", "level-1", "solver"],
              "timeout": 60}
    script = remote._RUNNER.replace("CONFIG", repr(json.dumps(config)))
    exec(compile(script, "<remote-runner>", "exec"), {})  # noqa: S102 -- trusted module script; subprocess fully stubbed
    first = json.loads((tmp_path / "remote-start.json").read_text())["started"]
    exec(compile(script, "<remote-runner>", "exec"), {})  # noqa: S102 -- needrestart restarting the runner's unit
    assert [argv[:2] for argv in calls].count(["docker", "run"]) == 1
    assert [argv[:2] for argv in calls].count(["docker", "wait"]) == 2
    assert json.loads((tmp_path / "remote-start.json").read_text())["started"] == first
    assert json.loads((tmp_path / "remote-done.json").read_text())["code"] == 0


def test_image_build_installs_and_preloads_solvers_then_captures_and_cleans_up(monkeypatch, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    remote.build_image()
    create = next(c for c in cloud.az_calls if c[:2] == ("vm", "create"))
    assert create[create.index("--size") + 1] == "Standard_HB368rs_v5"
    assert create[create.index("--location") + 1] == "eastus"
    assert create[create.index("--image") + 1] == remote.UBUNTU_IMAGE
    assert "docker.io, rsync, tmux, jq" in cloud.cloud_init[0]
    assert all(image in cloud.cloud_init[0] for image in remote.SOLVER_IMAGES)
    assert "super-secret-password" not in cloud.cloud_init[0]
    commands = [c["command"] for c in cloud.ssh_calls]
    assert any("waagent -deprovision+user" in c and "/root/.docker/config.json" in c for c in commands)
    deallocate = next(i for i, c in enumerate(cloud.az_calls) if c[:2] == ("vm", "deallocate"))
    generalize = next(i for i, c in enumerate(cloud.az_calls) if c[:2] == ("vm", "generalize"))
    capture = next(i for i, c in enumerate(cloud.az_calls) if c[:3] == ("sig", "image-version", "create"))
    delete = next(i for i, c in enumerate(cloud.az_calls) if c[:2] == ("vm", "delete"))
    assert deallocate < generalize < capture < delete
    version = cloud.az_calls[capture]
    assert version[version.index("--target-regions") + 1:] == ("eastus", "southcentralus")
    assert "galOpencad" in version and "opencad-solver" in version and "rg-opencad-hpc" in version


def test_gallery_prefers_latest_completed_replica_and_falls_back_to_ubuntu(monkeypatch):
    versions = [{"name": f"1.0.{n}", "id": f"gallery/{n}", "provisioningState": "Succeeded",
                 "publishingProfile": {"targetRegions": [{"name": "East US"}]}} for n in (1, 2, 3)]

    def az(*args):
        if args[:3] == ("sig", "image-version", "list"):
            return json.dumps(versions)
        version = args[args.index("--gallery-image-version") + 1]
        return {"replicationStatus": {"summary": [{"region": "East US", "state": "Replicating" if version == "1.0.3" else "Completed"}]}}

    monkeypatch.setattr(remote, "_az", az)
    assert remote._gallery_image("eastus") == "gallery/2"
    assert remote._gallery_image("southcentralus") == remote.UBUNTU_IMAGE

    def missing_gallery(*args):
        raise RuntimeError("ResourceGroupNotFound: gallery does not exist")

    monkeypatch.setattr(remote, "_az", missing_gallery)
    assert remote._gallery_image("eastus") == remote.UBUNTU_IMAGE


def test_status_cli_only_reads_regions_gallery_and_vms(monkeypatch, capsys):
    calls = []

    def az(*args):
        calls.append(args)
        if args[:2] == ("group", "list"):
            return json.dumps([{"name": "rg-opencad-eastus", "region": "eastus"}])
        if args[:3] == ("sig", "image-version", "list"):
            return json.dumps([{"name": "1.0.1"}])
        if args[:2] == ("vm", "list"):
            return json.dumps([{"name": "opencad-job"}])
        if args[:2] == ("snapshot", "list"):
            assert "failure-snapshot" in args[args.index("--query") + 1]
            return json.dumps([{"name": "opencad-request-x-os-failure", "deleteAfter": "2026-12-25"}])
        pytest.fail(f"unexpected mutating Azure status command: {args!r}")

    monkeypatch.setattr(remote, "_az", az)
    assert remote.main(["status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["regions"][0]["region"] == "eastus"
    assert status["gallery_versions"][0]["name"] == "1.0.1" and status["vms"][0]["name"] == "opencad-job"
    assert status["failure_snapshots"][0]["deleteAfter"] == "2026-12-25"
    assert len(calls) == 4


def test_provisioning_failure_retries_once_reports_error_and_deletes_vms(monkeypatch, tmp_path, cloud_setup):
    calls = []

    def az(*args):
        calls.append(args)
        if args[:2] == ("vm", "create"):
            raise RuntimeError("AllocationFailed: requested Azure capacity unavailable")
        return {}

    monkeypatch.setattr(remote, "_az", az)
    result = remote.run_many([_job(tmp_path)], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 2
    assert "AllocationFailed" in result["error"]
    assert len([c for c in calls if c[:2] == ("vm", "create")]) == 2
    assert len([c for c in calls if c[:2] == ("vm", "delete")]) == 2
    assert all(c[c.index("--location") + 1] == "eastus" for c in calls if c[:2] == ("vm", "create"))


def test_run_many_is_concurrent_cycles_hosts_and_preserves_job_order(monkeypatch):
    barrier = threading.Barrier(3)
    lock = threading.Lock()
    entered = []
    finished = []

    def run_job(job, spec, cancel):
        with lock:
            entered.append(job["index"])
        barrier.wait(timeout=2)
        time.sleep((2 - job["index"]) * 0.03)
        with lock:
            finished.append(job["index"])
        return {"code": 0, "index": job["index"], "region": spec.region}

    monkeypatch.setattr(remote, "_run_job", run_job)
    monkeypatch.setattr(remote, "_capacity", lambda spec: 2)
    results = remote.run_many([{"index": i} for i in range(3)], "azure:eastus:Standard_HB368rs_v5,azure:southcentralus:Standard_HB368rs_v5:spot")
    assert sorted(entered) == [0, 1, 2]
    assert finished[0] == 2
    assert [r["index"] for r in results] == [0, 1, 2]
    assert [r["region"] for r in results] == ["eastus", "southcentralus", "eastus"]


def test_a_spec_runs_at_most_the_jobs_its_quota_holds_at_once_and_the_rest_wait(monkeypatch):
    lock = threading.Lock()
    running = {"eastus": 0, "southcentralus": 0}
    peak = dict(running)

    def run_job(job, spec, cancel):
        with lock:
            running[spec.region] += 1
            peak[spec.region] = max(peak[spec.region], running[spec.region])
        time.sleep(0.05)
        with lock:
            running[spec.region] -= 1
        return {"code": 0, "index": job["index"], "region": spec.region}

    caps = {"eastus": 1, "southcentralus": 2}
    asked = []
    monkeypatch.setattr(remote, "_run_job", run_job)
    monkeypatch.setattr(remote, "_capacity", lambda spec: asked.append(spec.region) or caps[spec.region])
    results = remote.run_many([{"index": i} for i in range(7)], "azure:eastus:Standard_HB368rs_v5,azure:southcentralus:Standard_HB368rs_v5")
    assert [r["index"] for r in results] == list(range(7)) and all(r["code"] == 0 for r in results)
    assert peak == {"eastus": 1, "southcentralus": 2} and sorted(asked) == ["eastus", "southcentralus"]
    asked.clear()
    assert remote.run_many([{"index": 0}], "azure:eastus:Standard_HB368rs_v5")[0]["code"] == 0 and asked == []  # one job: no quota read


def test_capacity_follows_the_family_regional_and_spot_vcpu_quotas_and_the_environment_cap(monkeypatch):
    usage = {"standardHBv5Family": (0, 736), "cores": (100, 2000), "lowPriorityCores": (0, 1000)}
    monkeypatch.setattr(remote, "_cores", lambda region, size: 368)
    monkeypatch.setattr(remote, "_skus", lambda region: [{"name": "Standard_HB368rs_v5", "family": "standardHBv5Family"}])

    def az(*args):
        assert args == ("vm", "list-usage", "--location", "eastus")
        return json.dumps([{"name": {"value": k}, "currentValue": used, "limit": limit} for k, (used, limit) in usage.items()])

    monkeypatch.setattr(remote, "_az", az)
    monkeypatch.delenv("OPENCAD_REMOTE_MAX_VMS", raising=False)
    hb = remote.parse_specs("azure:eastus:Standard_HB368rs_v5")[0]
    assert remote._capacity(hb) == 2  # 736 free family vCPUs over 368 per VM
    usage["cores"] = (1500, 2000)
    assert remote._capacity(hb) == 1  # the regional total binds
    usage["standardHBv5Family"] = (500, 736)
    assert remote._capacity(hb) == 1  # full: one, which Azure itself then admits or refuses
    usage.update(standardHBv5Family=(0, 736), cores=(0, 2000))
    assert remote._capacity(remote.parse_specs("azure:eastus:Standard_HB368rs_v5:spot")[0]) == 2  # 1000 low-priority vCPUs
    monkeypatch.setenv("OPENCAD_REMOTE_MAX_VMS", "1")
    assert remote._capacity(hb) == 1
    monkeypatch.delenv("OPENCAD_REMOTE_MAX_VMS")

    def broken(*args):
        raise RuntimeError("az: not logged in")

    monkeypatch.setattr(remote, "_az", broken)
    assert remote._capacity(hb) == 1


def _contract():
    return SimpleNamespace(
        simulations=[Simulation.model_validate({"id": "cfd", "physics": "cfd_steady", "solver": "openfoam",
                                                "cases": ["design"], "settings": {"iterations": 100}})],
        observables=[], operating_cases=[SimpleNamespace(id="design")],
    )


def test_simulation_hosts_override_without_mutating_contract():
    contract = _contract()
    spec = "azure:eastus:Standard_HB368rs_v5:spot"
    original = contract.simulations[0].model_dump()
    sim = cli.simulation(contract, "cfd", "design", hosts=spec, sets=["iterations=900"])
    assert sim.settings == {"iterations": 900, "remote": spec}
    assert contract.simulations[0].model_dump() == original
    assert "remote" not in cli.simulation(contract, "cfd", "design").settings


def test_study_parser_forwards_hosts_and_preserves_generic_dry_run(monkeypatch, tmp_path):
    from opencad import assembly
    from opencad.assembly import simulate
    from opencad.sim import azure_cfd

    seen = []
    contract = _contract()
    contract.simulations[0].solver = "su2"
    ctx = SimpleNamespace(contract=contract, results_dir=tmp_path)
    monkeypatch.setattr(assembly.AsmCtx, "load", lambda *args, **kwargs: ctx)
    monkeypatch.setattr(simulate, "Geometry", lambda actx: object())

    def run(sim, obs, geom, cases, *, dry_root=None):
        seen.append(("generic", sim, dry_root))
        return {"status": "dry-run", "runs": []}

    def dispatch(sim, obs, geom, cases, *, dry_run):
        seen.append(("managed", sim, dry_run))
        return {"status": "dry-run", "runs": []}

    monkeypatch.setattr(simulate, "adapter", lambda solver: SimpleNamespace(run=run))
    monkeypatch.setattr(azure_cfd, "dispatch", dispatch)
    spec = "azure:southcentralus:Standard_HB368rs_v5"
    assert cli.main(["study", "assembly", "cfd", "--case", "design", "--hosts", spec, "--dry-run"]) == 0
    [(lane, sim, flag)] = seen
    assert (lane, flag) == ("managed", True) and sim.settings["remote"] == spec

    contract.simulations[0].solver = "calculix"
    contract.simulations[0].physics = "structural_static"
    assert cli.main(["study", "assembly", "cfd", "--case", "design", "--dry-run"]) == 0
    lane, sim, path = seen[1]
    assert lane == "generic" and sim.solver == "calculix" and path == tmp_path / "sim.dry-run"


def test_solver_preflight_refuses_a_partial_allocation(tmp_path, monkeypatch, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path)
    job["cpus"] = 2
    spec = f"azure:eastus:{remote.AZURE_SIZE}"
    result = remote.run_many([job], spec)[0]
    assert result["code"] != 0 and "full 368-core" in result["error"]
    assert not cloud.az_calls

    job["cpus"] = 368
    def wrong_cores(host, command, **kwargs):
        if command.startswith("sudo docker run --rm "):
            raise RuntimeError("OpenCAD Azure job requires 368 usable CPUs after the image entrypoint (nproc=2, affinity=368)")
        return cloud.ssh(host, command, **kwargs)

    monkeypatch.setattr(remote, "_ssh", wrong_cores)
    result = remote.run_many([job], spec)[0]
    assert result["code"] != 0 and "usable CPUs" in result["error"]
    assert json.loads((job["case_dir"] / "remote.json").read_text())["container_cores"] == 2
    assert not cloud.transfers
    assert _monitor_phases(job) == ["provision", "boot", "image"]
    assert not any("systemd-run" in call["command"] for call in cloud.ssh_calls)
    assert any(call[:2] == ("vm", "delete") for call in cloud.az_calls)


def test_ranked_sliding_solve_uploads_its_decomposed_inputs(tmp_path, monkeypatch, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path)
    job["upload_processors"] = True
    assert remote.run_many([job], f"azure:eastus:{remote.AZURE_SIZE}")[0]["code"] == 0
    upload = next(t for t in cloud.transfers if not t["pull"])
    assert "processor*" not in upload["exclude"] and "monitor*.json*" in upload["exclude"]


def test_remote_digest_is_checked_before_launch(tmp_path, monkeypatch, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path, image="opencfd/openfoam-default:2412@sha256:" + "c" * 64)
    result = remote.run_many([job], f"azure:eastus:{remote.AZURE_SIZE}")[0]
    assert result["code"] != 0 and "lacks the requested digest" in result["error"]
    assert not cloud.transfers
    assert _monitor_phases(job) == ["provision", "boot", "image"]
    assert not any("systemd-run" in call["command"] for call in cloud.ssh_calls)
    assert any(call[:2] == ("vm", "delete") for call in cloud.az_calls)


@pytest.mark.parametrize("unavailable", ["docker pull", "docker image inspect", "docker run --rm"])
def test_unavailable_image_or_cpu_probe_stops_before_upload(monkeypatch, tmp_path, cloud_setup, unavailable):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path)

    def unavailable_command(host, command, **kwargs):
        if unavailable in command:
            raise RuntimeError(f"{unavailable} unavailable")
        return cloud.ssh(host, command, **kwargs)

    monkeypatch.setattr(remote, "_ssh", unavailable_command)
    result = remote.run_many([job], f"azure:eastus:{remote.AZURE_SIZE}")[0]
    assert result["code"] == 2 and result["error"] == f"{unavailable} unavailable"
    assert not cloud.transfers
    assert _monitor_phases(job) == ["provision", "boot", "image"]
    assert not any("systemd-run" in call["command"] for call in cloud.ssh_calls)
    assert any(call[:2] == ("vm", "delete") for call in cloud.az_calls)


@pytest.mark.parametrize("probe_output", [
    "368\n", "OPENCAD_AZURE_CPU_PROBE stale 368\n", "OPENCAD_AZURE_CPU_PROBE {nonce} 2\n",
    "OPENCAD_AZURE_CPU_PROBE {nonce} 368 extra\n",
    "OPENCAD_AZURE_CPU_PROBE {nonce} 368\nOPENCAD_AZURE_CPU_PROBE {nonce} 368\n",
])
def test_cpu_probe_requires_one_current_complete_guard_record(monkeypatch, tmp_path, cloud_setup, probe_output):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path)

    def noisy_image(host, command, **kwargs):
        if command.startswith("sudo docker run --rm "):
            nonce = shlex.split(command)[-2]
            return "initializing solver\n" + probe_output.format(nonce=nonce)
        return cloud.ssh(host, command, **kwargs)

    monkeypatch.setattr(remote, "_ssh", noisy_image)
    result = remote.run_many([job], f"azure:eastus:{remote.AZURE_SIZE}")[0]
    assert result["code"] == 2 and "did not confirm" in result["error"]
    assert not cloud.transfers and _monitor_phases(job) == ["provision", "boot", "image"]


def test_remote_poll_reports_host_disk_and_container_finish(tmp_path):
    (tmp_path / "log.solver").write_text("iteration 1\n")
    output = io.StringIO()
    with redirect_stdout(output):
        exec(compile(remote._POLL.replace("DIRECTORY", repr(str(tmp_path))), "<remote-poll>", "exec"), {})  # noqa: S102 -- trusted module script
    host = json.loads(output.getvalue())["host"]
    assert host["disk_total_gb"] > 0 and 0 <= host["disk_free_gb"] <= host["disk_total_gb"]
    if Path("/proc/stat").exists():
        assert host["boot_time"] > 0


def test_a_vm_that_restarted_under_the_container_aborts_at_once_with_the_reason():
    from opencad.sim import monitor

    started = "2026-12-11T20:23:16.939837598Z"
    snapshot = {"done": None, "phase": "solver", "container": {"status": "exited", "started_at": started},
                "host": {"boot_time": 1797029700.0}}  # 22:55:00Z, after the container started
    assert "VM restarted at 2026-12-11T22:55:00Z" in monitor._rebooted(snapshot)
    assert monitor._rebooted({**snapshot, "host": {"boot_time": 1797020000.0}}) is None  # booted before the start
    assert monitor._rebooted({**snapshot, "host": {}}) is None


def test_compact_watchdog_abort_saves_bounded_host_facts_before_teardown(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    elapsed = [0.0]
    monkeypatch.setattr(remote.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(remote, "_pause", lambda cancel, seconds: elapsed.__setitem__(0, elapsed[0] + seconds))
    job = _job(tmp_path)
    job.update(compact_handback={"receipts": ["receipt.json"]}, work_mount="/opencad-job")
    asked = []

    def facts(argv, *, payload=b"", timeout=120, limit=0):
        asked.append(payload.decode())
        assert not any(c[:2] == ("vm", "delete") for c in cloud.az_calls)
        return b"== boots\n-1 ... \n == kernel log, previous boot (tail)\nkernel BUG at ...\n"

    monkeypatch.setattr(remote.remote_artifacts, "bounded_command", facts)
    monkeypatch.setattr(remote, "_poll_compact", lambda host, directory: {
        "done": None, "phase": "solver", "progress": "", "container": {"status": "exited", "started_at": "2026-12-11T20:23:16Z"},
        "host": {"boot_time": 1797029700.0, "disk_free_gb": 120.0, "disk_total_gb": 248.0}, "files": {}, "checkpoints": []})
    monkeypatch.setattr(remote, "_artifact_transport", lambda host, request, **limits: {"files": {}})
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 124 and "VM restarted at" in result["error"]
    saved = json.loads(Path(result["diagnostics"]).read_text())
    assert "kernel BUG" in saved["facts"] and "journalctl -k -b -1" in asked[0] and "/data/case-one" in asked[0]
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)


def test_job_vms_send_their_serial_console_to_managed_boot_diagnostics(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    job = _job(tmp_path)
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 0
    vm = result["host"]["vm"]
    create = next(i for i, c in enumerate(cloud.az_calls) if c[:2] == ("vm", "create"))
    # no --storage: Azure-managed storage, nothing to create or clean up
    assert cloud.az_calls.index(("vm", "boot-diagnostics", "enable", "-g", "rg-opencad-eastus", "-n", vm)) > create
    metadata = json.loads((job["case_dir"] / "remote.json").read_text())
    assert metadata["boot_diagnostics"] == {"enabled": True, "storage": "managed"}
    assert "failure_evidence" not in result and not any(c[:2] == ("snapshot", "create") for c in cloud.az_calls)

    def no_boot_diagnostics(*args):
        if args[:3] == ("vm", "boot-diagnostics", "enable"):
            raise RuntimeError("OperationNotAllowed: boot diagnostics")
        return cloud.az(*args)

    monkeypatch.setattr(remote, "_az", no_boot_diagnostics)
    (tmp_path / "again").mkdir()
    job = _job(tmp_path / "again")
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 0 and result["host"]["boot_diagnostics"]["enabled"] is False
    assert "OperationNotAllowed" in result["host"]["boot_diagnostics"]["error"]


def _managed_request(tmp_path, name="request-nq6m71r2", **kwargs):
    job = _job(tmp_path, **kwargs)
    case = job["case_dir"].rename(tmp_path / name)
    job.update(case_dir=case, log=case / "container.log", compact_handback={"receipts": ["receipt.json"]},
               work_mount="/opencad-job")
    return job


def test_unexplained_managed_failure_keeps_serial_console_and_os_disk_snapshot_then_deletes_the_vm(
        monkeypatch, tmp_path, cloud_setup):
    from datetime import UTC, date, datetime

    cloud = FakeCloud(monkeypatch)
    elapsed = [0.0]
    monkeypatch.setattr(remote.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(remote, "_pause", lambda cancel, seconds: elapsed.__setitem__(0, elapsed[0] + seconds))
    job = _managed_request(tmp_path)
    console = "https://md-abc.blob.storage.azure.net/x/vm.serialconsole.log?sv=1&sig=secret"

    def az(*args):
        if args[:3] == ("vm", "boot-diagnostics", "get-boot-log-uris"):
            cloud.az_calls.append(args)
            return {"serialConsoleLogBlobUri": console, "consoleScreenshotBlobUri": "https://md-abc/x.bmp"}
        if args[:2] == ("snapshot", "create"):
            assert not any(c[:2] == ("vm", "delete") for c in cloud.az_calls)
            cloud.az_calls.append(args)
            return {"id": "/subscriptions/test/snapshots/" + args[args.index("-n") + 1]}
        return cloud.az(*args)

    monkeypatch.setattr(remote, "_az", az)
    monkeypatch.setattr(remote, "_download_tail", lambda url: (url == console) * b"[ 9876.5] Kernel panic - not syncing\n")
    monkeypatch.setattr(remote.remote_artifacts, "bounded_command", lambda argv, **limits: b"== boots\n")
    monkeypatch.setattr(remote, "_poll_compact", lambda host, directory: {
        "done": None, "phase": "solver", "progress": "", "container": {"status": "exited", "started_at": "2026-12-11T20:23:16Z"},
        "host": {"boot_time": 1797029700.0}, "files": {}, "checkpoints": []})
    monkeypatch.setattr(remote, "_artifact_transport", lambda host, request, **limits: {"files": {}})
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 124 and "VM restarted at" in result["error"]
    vm, evidence = result["host"]["vm"], result["failure_evidence"]
    assert "VM restarted at" in evidence["reason"]
    assert Path(evidence["serial_log"]).read_bytes() == b"[ 9876.5] Kernel panic - not syncing\n"
    assert Path(evidence["serial_log"]).parent == job["case_dir"] / "diagnostics"
    create = next(c for c in cloud.az_calls if c[:2] == ("snapshot", "create"))
    assert create[create.index("-g") + 1] == "rg-opencad-eastus" and create[create.index("-n") + 1] == f"{vm}-os-failure"
    assert create[create.index("--source") + 1] == f"{vm}-os" and create[create.index("--incremental") + 1] == "true"
    tags = create[create.index("--tags") + 1:]
    assert {"opencad=failure-snapshot", "request=nq6m71r2", f"vm={vm}"} <= set(tags)
    assert next(t for t in tags if t.startswith("reason=")).startswith("reason=watchdog: VM restarted at 2026-12-11T22:55:00Z")
    after = next(t.removeprefix("delete-after=") for t in tags if t.startswith("delete-after="))
    assert (date.fromisoformat(after) - datetime.now(UTC).date()).days in (13, 14)
    snapshot = evidence["snapshot"]
    assert snapshot["id"].endswith(f"{vm}-os-failure") and snapshot["delete_after"] == after
    assert snapshot["cleanup"] == f"az snapshot delete -g rg-opencad-eastus -n {vm}-os-failure"
    calls = [c[:2] for c in cloud.az_calls]
    assert calls.index(("snapshot", "create")) < calls.index(("vm", "delete"))
    metadata = json.loads((job["case_dir"] / "remote.json").read_text())
    assert metadata["failure_evidence"]["snapshot"]["name"] == f"{vm}-os-failure"


def test_evidence_failures_never_stop_the_teardown_and_days_zero_takes_no_snapshot(monkeypatch, tmp_path, cloud_setup):
    cloud = FakeCloud(monkeypatch)
    elapsed = [0.0]
    monkeypatch.setattr(remote.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(remote, "_pause", lambda cancel, seconds: elapsed.__setitem__(0, elapsed[0] + seconds))

    def az(*args):
        if args[:3] == ("vm", "boot-diagnostics", "get-boot-log-uris") or args[:2] == ("snapshot", "create"):
            cloud.az_calls.append(args)
            raise RuntimeError("AuthorizationFailed: no snapshot rights")
        return cloud.az(*args)

    def unreachable(host, directory):
        raise RuntimeError("ssh: connect to host 192.0.2.9 port 22: Connection timed out")

    monkeypatch.setattr(remote, "_az", az)
    monkeypatch.setattr(remote, "_poll_compact", unreachable)
    monkeypatch.setattr(remote, "_artifact_transport", lambda host, request, **limits: {"files": {}})
    job = _managed_request(tmp_path, timeout=60)
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    # the VM never answered again: the launcher's deadline, no remote-done.json, no watchdog verdict
    assert result["code"] == 124 and "without remote-done.json" in result["failure_evidence"]["reason"]
    assert "AuthorizationFailed" in result["failure_evidence"]["serial_error"]
    assert "AuthorizationFailed" in result["failure_evidence"]["snapshot"]["error"]
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls) and "cleanup_error" not in result

    monkeypatch.setenv("OPENCAD_REMOTE_SNAPSHOT_DAYS", "0")
    cloud.az_calls.clear()
    elapsed[0] = 0.0
    (tmp_path / "off").mkdir()
    job = _managed_request(tmp_path / "off", timeout=60)
    result = remote.run_many([job], "azure:eastus:Standard_HB368rs_v5")[0]
    assert result["code"] == 124 and "snapshot" not in result["failure_evidence"]
    assert not any(c[:2] == ("snapshot", "create") for c in cloud.az_calls)
    assert any(c[:2] == ("vm", "delete") for c in cloud.az_calls)


def test_console_tail_drops_page_blob_padding_and_keeps_the_last_bytes(monkeypatch):
    class Response(io.BytesIO):
        def __exit__(self, *exc):
            return False

    body = b"boot 1\n" + b"\0" * 5000 + b"panic\n" + b"\0" * 3000
    opened = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout: opened.append(url) or Response(body))
    url = "https://md-abc.blob.storage.azure.net/x/vm.serialconsole.log?sig=s"
    assert remote._download_tail(url, limit=10) == b"t 1\npanic\n"
    assert remote._download_tail(url, limit=100, read_limit=7) == b"boot 1\n"
    assert opened == [url, url]
    with pytest.raises(ValueError, match="https"):
        remote._download_tail("http://md-abc.blob.storage.azure.net/x.log")


def test_prune_deletes_only_failure_snapshots_past_their_date(monkeypatch, capsys):
    calls = []
    rows = [{"name": "old", "id": "/s/old", "deleteAfter": "2026-12-01"},
            {"name": "new", "id": "/s/new", "deleteAfter": "2026-12-30"},
            {"name": "undated", "id": "/s/undated", "deleteAfter": None}]

    def az(*args):
        calls.append(args)
        if args[:2] == ("snapshot", "list"):
            assert "failure-snapshot" in args[args.index("--query") + 1]
            return json.dumps(rows)
        if args[:2] == ("snapshot", "delete"):
            return ""
        pytest.fail(f"unexpected Azure command: {args!r}")

    monkeypatch.setattr(remote, "_az", az)
    plan = remote.prune_snapshots(dry_run=True, today="2026-12-11")
    assert plan["expired"] == ["old"] and plan["kept"] == ["new", "undated"] and len(calls) == 1
    done = remote.prune_snapshots(today="2026-12-11")
    assert done["expired"] == ["old"] and calls[-1] == ("snapshot", "delete", "--ids", "/s/old")
    assert not any(c[:2] == ("snapshot", "delete") and "/s/new" in c for c in calls)
    assert remote.main(["prune-snapshots", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
